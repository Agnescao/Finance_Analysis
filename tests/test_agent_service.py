import unittest

from finance_rag.agent.service import (
    AgentTurnContext,
    FinanceChatAgent,
    _expand_metrics,
    _normalize_years,
    _resolve_language,
    _resolve_output_format,
    _resolve_preferred_metrics,
)
from finance_rag.agent.clarification import ClarificationPolicy
from finance_rag.memory.base import MemoryBackend, MemoryRecord
from finance_rag.memory.service import UserPreferenceMemory
from finance_rag.rag.retriever import RetrievalResult, RetrievedChunk


class _StubMemoryBackend(MemoryBackend):
    def get_memory(self, user_id: str) -> MemoryRecord:
        return MemoryRecord(user_id=user_id, preferences={}, semantic_memories=[])

    def update_memory(self, user_id: str, updates: dict[str, object]) -> MemoryRecord:
        return MemoryRecord(user_id=user_id, preferences=dict(updates), semantic_memories=[])


class _StubRetriever:
    def retrieve(self, query: str) -> RetrievalResult:
        chunks = [
            RetrievedChunk(
                chunk_id="citi-stub",
                doc_id="citi-stub",
                bank="Citi",
                year="2025",
                report_type="annual_report",
                source_type="pdf",
                path="stub.pdf",
                page_start=8,
                page_end=8,
                page_label="page 8",
                section_title="",
                chunk_kind="text",
                metric_tags=["revenue", "net_profit"],
                source_priority=100,
                has_table=False,
                has_numbers=True,
                excerpt="Citi revenue growth was 6% and net income increased 13%.",
                score=0.9,
            )
        ]
        lowered = query.lower()
        if "standard chartered" in lowered:
            chunks.append(
                RetrievedChunk(
                    chunk_id="sc-stub",
                    doc_id="sc-stub",
                    bank="Standard Chartered",
                    year="2025",
                    report_type="annual_report",
                    source_type="pdf",
                    path="stub-sc.pdf",
                    page_start=12,
                    page_end=12,
                    page_label="page 12",
                    section_title="",
                    chunk_kind="text",
                    metric_tags=["revenue", "capital"],
                    source_priority=100,
                    has_table=False,
                    has_numbers=True,
                    excerpt="Standard Chartered operating income increased and CET1 remained strong.",
                    score=0.88,
                )
            )
        return RetrievalResult(
            query=query,
            documents=[],
            strategy="local-metadata-fallback",
            chunks=chunks,
        )


class AgentServicePlanningTests(unittest.TestCase):
    def test_post_retrieval_does_not_trigger_r4_when_single_year_chunks_already_disclose_growth(self) -> None:
        policy = ClarificationPolicy()
        retrieval = RetrievalResult(
            query="compare the financial situations of standard chartered and citi in 2024 focusing on profitability, revenue growth, capital adequacy, asset quality, and shareholder return",
            documents=[],
            strategy="milvus-hybrid-bm25-hnsw",
            chunks=[
                RetrievedChunk(
                    chunk_id="citi-2024",
                    doc_id="citi-2024",
                    bank="Citi",
                    year="2024",
                    report_type="annual_report",
                    source_type="pdf",
                    path="stub.pdf",
                    page_start=14,
                    page_end=14,
                    page_label="page 14",
                    section_title="",
                    chunk_kind="text",
                    metric_tags=["revenue", "net_profit", "capital"],
                    source_priority=100,
                    has_table=False,
                    has_numbers=True,
                    excerpt="Citi's positive operating leverage in 2024 was driven by revenue growth of 3%, with disciplined expense management down 4%.",
                    score=0.9,
                ),
                RetrievedChunk(
                    chunk_id="sc-2024",
                    doc_id="sc-2024",
                    bank="Standard Chartered",
                    year="2024",
                    report_type="annual_report",
                    source_type="pdf",
                    path="stub-sc.pdf",
                    page_start=26,
                    page_end=26,
                    page_label="page 26",
                    section_title="",
                    chunk_kind="text",
                    metric_tags=["revenue", "profit_before_tax", "rote", "capital"],
                    source_priority=100,
                    has_table=False,
                    has_numbers=True,
                    excerpt="RoTE of 11.7 per cent was up 160 basis points year-on-year, and operating income growth was 14 per cent to $19.7 billion.",
                    score=0.88,
                ),
            ],
        )

        result = policy.check_post_retrieval(
            query=retrieval.query,
            retrieval=retrieval,
            memory=MemoryRecord(user_id="demo-user", preferences={}, semantic_memories=[]),
        )

        self.assertFalse(result.needs_clarification)
        self.assertNotEqual(result.trigger_code, "R4")

    def test_build_plan_for_summary_defaults_to_core_financial_metrics(self) -> None:
        agent = FinanceChatAgent(
            memory=UserPreferenceMemory(_StubMemoryBackend()),
            retriever=_StubRetriever(),
            enable_hitl=False,
            llm_api_key="",
        )

        plan = agent._build_plan(
            "can you summary 2024 Standard Chartered and Citi annual reports?",
            MemoryRecord(user_id="demo-user", preferences={}, semantic_memories=[]),
        )

        self.assertIn("total_assets", plan.preferred_metrics)
        self.assertIn("loans", plan.preferred_metrics)
        self.assertIn("deposits", plan.preferred_metrics)
        self.assertIn("total assets", plan.retrieval_query)
        self.assertIn("customer deposits", plan.retrieval_query)

    def test_build_plan_for_explicit_growth_year_uses_prior_year_baseline_hint_not_plus_one_year(self) -> None:
        agent = FinanceChatAgent(
            memory=UserPreferenceMemory(_StubMemoryBackend()),
            retriever=_StubRetriever(),
            enable_hitl=False,
            llm_api_key="",
        )

        plan = agent._build_plan(
            "Compare the revenue and net profit growth rates of Standard Chartered and Citi in 2024 based on reported profit.",
            MemoryRecord(user_id="demo-user", preferences={}, semantic_memories=[]),
        )

        self.assertIn("2024", plan.retrieval_query)
        self.assertIn("prior-year baseline", plan.retrieval_query)
        self.assertNotIn("2025", plan.retrieval_query)

    def test_fallback_summary_includes_numeric_metric_snapshot(self) -> None:
        agent = FinanceChatAgent(
            memory=UserPreferenceMemory(_StubMemoryBackend()),
            retriever=_StubRetriever(),
            enable_hitl=False,
            llm_api_key="",
        )

        response = agent.chat(
            user_id="demo-user",
            query="can you summary 2025 Citi annual report?",
            session_id="summary-numbers",
        )

        self.assertIn("### Citi", response.message)
        self.assertIn("page 8", response.message)
        self.assertIn("### Citi", response.message)
        self.assertIn("6%", response.message)
        self.assertIn("13%", response.message)

    def test_compare_with_dimensions_preserves_numeric_snapshot(self) -> None:
        agent = FinanceChatAgent(
            memory=UserPreferenceMemory(_StubMemoryBackend()),
            retriever=_StubRetriever(),
            enable_hitl=False,
            llm_api_key="",
        )

        response = agent.chat(
            user_id="demo-user",
            query="Compare the financial situations of Standard Chartered and Citi in 2025 focusing on profitability, revenue growth, capital adequacy, and asset quality",
            session_id="dimension-compare",
        )

        self.assertIn("### Citi", response.message)
        self.assertIn("page 8", response.message)
        self.assertIn("### Citi", response.message)
        self.assertIn("6%", response.message)
        self.assertIn("13%", response.message)

    def test_resolve_preferred_metrics_merges_query_and_memory_metrics(self) -> None:
        metrics = _resolve_preferred_metrics(
            "compare the revenue and net profit growth rate of standard chartered vs citi",
            {"preferred_metrics": "net_profit"},
        )

        self.assertEqual(metrics, ["revenue", "net_profit"])

    def test_expand_metrics_reported_profit_is_bank_agnostic(self) -> None:
        expanded = _expand_metrics(["net_profit"], "reported")

        self.assertEqual(len(expanded), 1)
        self.assertIn("net income", expanded[0])
        self.assertNotIn("Citigroup", expanded[0])

    def test_growth_query_without_explicit_year_does_not_fall_back_to_memory_year(self) -> None:
        years = _normalize_years(
            "compare the revenue and net profit growth rate of standard chartered vs citi",
            {"preferred_year": "2024"},
        )

        self.assertEqual(years, [])

    def test_english_query_defaults_to_chinese_without_saved_preference(self) -> None:
        language = _resolve_language("compare revenue growth of standard chartered vs citi", {})

        self.assertEqual(language, "zh")

    def test_explicit_english_request_overrides_default_language(self) -> None:
        language = _resolve_language("compare revenue growth of standard chartered vs citi, answer in english", {})

        self.assertEqual(language, "en")

    def test_output_format_defaults_to_plain_text_without_saved_preference(self) -> None:
        output_format = _resolve_output_format("compare revenue growth of standard chartered vs citi", {})

        self.assertEqual(output_format, "text")

    def test_chat_discards_react_draft_without_tool_execution(self) -> None:
        agent = FinanceChatAgent(
            memory=UserPreferenceMemory(_StubMemoryBackend()),
            retriever=_StubRetriever(),
            enable_hitl=False,
            llm_api_key="",
        )
        agent._react_enabled = True
        agent._run_react_turn = lambda turn: "ungrounded react draft"  # type: ignore[method-assign]

        response = agent.chat(
            user_id="demo-user",
            query="compare the revenue and net profit growth rate of standard chartered vs citi",
            session_id="test",
        )

        self.assertNotEqual(response.message, "ungrounded react draft")
        self.assertIn("2025", response.message)

    def test_chat_regenerates_final_answer_after_react_tool_execution(self) -> None:
        agent = FinanceChatAgent(
            memory=UserPreferenceMemory(_StubMemoryBackend()),
            retriever=_StubRetriever(),
            enable_hitl=False,
            llm_api_key="",
        )
        agent._react_enabled = True

        def _stub_react(turn) -> str:
            turn.plan = agent._build_plan(turn.query, turn.effective_memory_record)
            turn.retrieval = agent.retriever.retrieve(turn.plan.retrieval_query)
            return "generic react prose without numbers"

        agent._run_react_turn = _stub_react  # type: ignore[method-assign]

        response = agent.chat(
            user_id="demo-user",
            query="can you summary 2025 Citi annual report?",
            session_id="react-regenerate",
        )

        self.assertNotEqual(response.message, "generic react prose without numbers")
        self.assertIn("6%", response.message)
        self.assertIn("13%", response.message)

    def test_retrieve_financial_evidence_uses_planned_query_not_react_override(self) -> None:
        captured_queries: list[str] = []

        class _CapturingRetriever(_StubRetriever):
            def retrieve(self, query: str) -> RetrievalResult:
                captured_queries.append(query)
                return super().retrieve(query)

        class _ToolWrapper:
            def __init__(self, fn, name: str) -> None:
                self.fn = fn
                self.metadata = type("Metadata", (), {"name": name})()

        class _FunctionToolStub:
            @staticmethod
            def from_defaults(*, fn, name: str, description: str):
                return _ToolWrapper(fn, name)

        agent = FinanceChatAgent(
            memory=UserPreferenceMemory(_StubMemoryBackend()),
            retriever=_CapturingRetriever(),
            enable_hitl=False,
            llm_api_key="",
        )
        agent._function_tool_cls = _FunctionToolStub

        query = "Compare the revenue and net profit growth rates of Standard Chartered and Citi in 2024 based on reported profit."
        turn = AgentTurnContext(
            user_id="demo-user",
            session_id="planned-query",
            query=query,
            long_term_memory=MemoryRecord(user_id="demo-user", preferences={}, semantic_memories=[]),
            session_preferences={},
            effective_memory_record=MemoryRecord(user_id="demo-user", preferences={}, semantic_memories=[]),
            route_result="numeric_compare",
        )
        turn.plan = agent._build_plan(query, turn.effective_memory_record)

        tools = agent._build_react_tools(turn)
        retrieve_tool = next(tool for tool in tools if tool.metadata.name == "retrieve_financial_evidence")
        retrieve_tool.fn("Compare the revenue and net profit growth rates of Standard Chartered and Citi in 2024")

        self.assertEqual(len(captured_queries), 1)
        self.assertIn("prior-year baseline", captured_queries[0])

    def test_clarification_reply_keeps_original_compare_entities(self) -> None:
        agent = FinanceChatAgent(
            memory=UserPreferenceMemory(_StubMemoryBackend()),
            retriever=_StubRetriever(),
            llm_api_key="",
        )

        first = agent.chat(
            user_id="demo-user",
            query="compare the financial situations of standard chartered and citi in 2025",
            session_id="clarification-test",
        )
        self.assertTrue(first.needs_user_input)
        self.assertEqual(first.trigger_code, "P3")

        second = agent.chat(
            user_id="demo-user",
            query="profitability, revenue growth, capital adequacy, and asset quality",
            session_id="clarification-test",
        )

        self.assertNotEqual(second.trigger_code, "P1")
        self.assertNotIn("哪家银行", second.message)
        self.assertNotIn("Standard Chartered、Citi，还是两家对比", second.message)


if __name__ == "__main__":
    unittest.main()
