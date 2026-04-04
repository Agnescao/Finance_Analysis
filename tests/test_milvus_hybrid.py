import unittest

from finance_rag.rag.milvus_hybrid import (
    MilvusCollectionManager,
    _dedupe_hits_by_text,
    _merge_hits_preserving_order,
    _missing_expected_banks,
    _rebalance_hits_for_expected_banks,
    _rerank_hits,
    build_milvus_expr,
)


def _make_hit(chunk_id: str, bank: str, score: float) -> dict[str, object]:
    return {
        "entity": {
            "chunk_id": chunk_id,
            "bank": bank,
        },
        "distance": score,
    }


class MilvusHybridHelperTests(unittest.TestCase):
    def test_build_milvus_expr_deduplicates_years(self) -> None:
        expr = build_milvus_expr(
            "Compare the revenue growth of Standard Chartered vs Citi in 2024 and 2024",
        )

        self.assertEqual(
            expr,
            'source_type == "pdf" and bank in ["Standard Chartered", "Citi"] and year in [2024]',
        )

    def test_rebalance_hits_preserves_multi_bank_coverage(self) -> None:
        hits = [
            _make_hit("citi-1", "Citi", 0.99),
            _make_hit("citi-2", "Citi", 0.98),
            _make_hit("citi-3", "Citi", 0.97),
            _make_hit("citi-4", "Citi", 0.96),
            _make_hit("citi-5", "Citi", 0.95),
            _make_hit("sc-1", "Standard Chartered", 0.70),
        ]

        rebalanced = _rebalance_hits_for_expected_banks(
            hits,
            ["Standard Chartered", "Citi"],
            top_k=5,
        )

        self.assertEqual(len(rebalanced), 5)
        banks = [hit["entity"]["bank"] for hit in rebalanced]
        self.assertIn("Standard Chartered", banks)
        self.assertIn("Citi", banks)

    def test_rebalance_hits_can_keep_two_hits_per_bank(self) -> None:
        hits = [
            _make_hit("citi-1", "Citi", 0.99),
            _make_hit("citi-2", "Citi", 0.98),
            _make_hit("citi-3", "Citi", 0.97),
            _make_hit("sc-1", "Standard Chartered", 0.96),
            _make_hit("sc-2", "Standard Chartered", 0.95),
            _make_hit("sc-3", "Standard Chartered", 0.94),
        ]

        rebalanced = _rebalance_hits_for_expected_banks(
            hits,
            ["Standard Chartered", "Citi"],
            top_k=6,
            min_per_bank=2,
        )

        banks = [hit["entity"]["bank"] for hit in rebalanced]
        self.assertGreaterEqual(banks.count("Standard Chartered"), 2)
        self.assertGreaterEqual(banks.count("Citi"), 2)

    def test_missing_expected_banks_detects_uncovered_bank(self) -> None:
        missing = _missing_expected_banks(
            [
                _make_hit("citi-1", "Citi", 0.99),
                _make_hit("citi-2", "Citi", 0.98),
            ],
            ["Standard Chartered", "Citi"],
        )

        self.assertEqual(missing, ["Standard Chartered"])

    def test_merge_hits_preserving_order_deduplicates_chunk_ids(self) -> None:
        merged = _merge_hits_preserving_order(
            [_make_hit("citi-1", "Citi", 0.99)],
            [
                _make_hit("citi-1", "Citi", 0.90),
                _make_hit("sc-1", "Standard Chartered", 0.80),
            ],
        )

        chunk_ids = [hit["entity"]["chunk_id"] for hit in merged]
        self.assertEqual(chunk_ids, ["citi-1", "sc-1"])

    def test_dedupe_hits_by_text_removes_identical_content(self) -> None:
        hits = [
            {
                "entity": {
                    "chunk_id": "citi-2025-10k",
                    "bank": "Citi",
                    "year": "2025",
                    "text": "Citi revenue growth of 6% and net income increased 13%.",
                },
                "distance": 0.90,
            },
            {
                "entity": {
                    "chunk_id": "citi-2025-ar",
                    "bank": "Citi",
                    "year": "2025",
                    "text": "Citi   revenue growth of 6% and net income increased 13%.",
                },
                "distance": 0.89,
            },
        ]

        deduped = _dedupe_hits_by_text(hits)

        self.assertEqual(len(deduped), 1)
        self.assertEqual(deduped[0]["entity"]["chunk_id"], "citi-2025-10k")

    def test_rerank_hits_prefers_latest_year_metric_match_for_growth_queries(self) -> None:
        hits = [
            {
                "entity": {
                    "chunk_id": "citi-2024-tax",
                    "bank": "Citi",
                    "year": "2024",
                    "metric_tags": "",
                    "text": "Income taxes and deferred tax assets.",
                },
                "distance": 0.60,
            },
            {
                "entity": {
                    "chunk_id": "citi-2025-revenue",
                    "bank": "Citi",
                    "year": "2025",
                    "metric_tags": "revenue",
                    "text": "Citigroup revenues of $85.2 billion in 2025 increased 6% on a reported basis.",
                },
                "distance": 0.58,
            },
        ]

        reranked = _rerank_hits("compare citi revenue growth rate", hits)

        self.assertEqual(reranked[0]["entity"]["chunk_id"], "citi-2025-revenue")

    def test_rerank_hits_prefers_metric_rich_summary_chunks(self) -> None:
        hits = [
            {
                "entity": {
                    "chunk_id": "sc-2024-note",
                    "bank": "Standard Chartered",
                    "year": "2024",
                    "metric_tags": "",
                    "text": (
                        "Related party transactions continued. Post balance sheet events. "
                        "Amounts owed by subsidiary undertakings were neither past due nor impaired."
                    ),
                },
                "distance": 0.86,
            },
            {
                "entity": {
                    "chunk_id": "sc-2024-summary",
                    "bank": "Standard Chartered",
                    "year": "2024",
                    "metric_tags": "revenue,net_profit,total_assets,deposits",
                    "text": (
                        "Financial summary. Total assets increased, customer deposits grew, "
                        "and profit before tax improved in 2024."
                    ),
                },
                "distance": 0.78,
            },
        ]

        reranked = _rerank_hits("summary of 2024 annual reports for Standard Chartered", hits)

        self.assertEqual(reranked[0]["entity"]["chunk_id"], "sc-2024-summary")

    def test_rerank_hits_penalizes_definition_chunks_for_summary(self) -> None:
        hits = [
            {
                "entity": {
                    "chunk_id": "citi-2024-definition",
                    "bank": "Citi",
                    "year": "2024",
                    "metric_tags": "revenue,net_profit,capital",
                    "text": (
                        "NIM: Net interest margin expressed as a yield percentage. "
                        "Non-GAAP financial measure. CODM: Chief operating decision maker."
                    ),
                },
                "distance": 0.90,
            },
            {
                "entity": {
                    "chunk_id": "citi-2024-summary",
                    "bank": "Citi",
                    "year": "2024",
                    "metric_tags": "revenue,net_profit,capital",
                    "text": (
                        "Executive summary. Revenue growth of 3%, expenses down 4%, "
                        "and improved overall business performance in 2024."
                    ),
                },
                "distance": 0.84,
            },
        ]

        reranked = _rerank_hits("summary of 2024 Citi annual report", hits)

        self.assertEqual(reranked[0]["entity"]["chunk_id"], "citi-2024-summary")

    def test_delete_by_doc_ids_builds_expected_filter(self) -> None:
        class _FakeClient:
            def __init__(self) -> None:
                self.calls: list[tuple[str, str]] = []

            def delete(self, *, collection_name: str, filter: str) -> dict[str, int]:
                self.calls.append((collection_name, filter))
                return {"deleted_count": 2}

        manager = object.__new__(MilvusCollectionManager)
        manager.client = _FakeClient()
        manager.settings = type("Settings", (), {"collection_name": "finance_reports_v1"})()

        deleted = MilvusCollectionManager.delete_by_doc_ids(manager, ["sc_2025_ar", "citi_2025_annual_report"])

        self.assertEqual(deleted, 2)
        self.assertEqual(
            manager.client.calls,
            [
                (
                    "finance_reports_v1",
                    'doc_id in ["sc_2025_ar", "citi_2025_annual_report"]',
                )
            ],
        )


if __name__ == "__main__":
    unittest.main()
