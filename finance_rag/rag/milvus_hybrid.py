from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import inspect
import logging
import re
import time

from .catalog import ReportCatalog, ReportDocument
from .chunking import detect_metric_tags
from .embeddings import OpenAIEmbeddingClient
from .mineru_loader import MinerUContentLoader
from .retriever import RetrievedChunk, RetrievalResult


LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class MilvusSettings:
    uri: str
    user: str = "root"
    password: str = ""
    token: str = ""
    db_name: str = "default"
    collection_name: str = "finance_reports_v1"
    embedding_model: str = "text-embedding-3-small"
    dense_weight: float = 0.7
    sparse_weight: float = 0.3
    top_k: int = 5


class MilvusCollectionManager:
    def __init__(self, settings: MilvusSettings, *, embedding_client: OpenAIEmbeddingClient) -> None:
        try:
            from pymilvus import DataType, Function, FunctionType, MilvusClient
        except ImportError as exc:
            raise RuntimeError("`pymilvus` is required for Milvus collection management.") from exc
        self._DataType = DataType
        self._Function = Function
        self._FunctionType = FunctionType
        self.client = MilvusClient(
            uri=settings.uri,
            user=settings.user or None,
            password=settings.password or None,
            token=settings.token or None,
            db_name=settings.db_name,
        )
        self.settings = settings
        self.embedding_client = embedding_client

    def prepare_collection(self, *, recreate: bool) -> None:
        self._ensure_database()
        has_collection = self.client.has_collection(collection_name=self.settings.collection_name)
        if has_collection and not recreate:
            return
        if has_collection and recreate:
            self.client.drop_collection(collection_name=self.settings.collection_name)
        self._create_collection()

    def recreate_collection(self) -> None:
        self.prepare_collection(recreate=True)

    def _create_collection(self) -> None:
        schema = self.client.create_schema(auto_id=False, enable_dynamic_field=False)
        schema.add_field(field_name="chunk_id", datatype=self._DataType.VARCHAR, is_primary=True, max_length=128)
        schema.add_field(field_name="doc_id", datatype=self._DataType.VARCHAR, max_length=64)
        schema.add_field(field_name="bank", datatype=self._DataType.VARCHAR, max_length=64)
        schema.add_field(field_name="year", datatype=self._DataType.INT64)
        schema.add_field(field_name="report_type", datatype=self._DataType.VARCHAR, max_length=32)
        schema.add_field(field_name="source_type", datatype=self._DataType.VARCHAR, max_length=16)
        schema.add_field(field_name="file_name", datatype=self._DataType.VARCHAR, max_length=256)
        schema.add_field(field_name="source_path", datatype=self._DataType.VARCHAR, max_length=512)
        schema.add_field(field_name="page_start", datatype=self._DataType.INT64)
        schema.add_field(field_name="page_end", datatype=self._DataType.INT64)
        schema.add_field(field_name="page_label", datatype=self._DataType.VARCHAR, max_length=64)
        schema.add_field(field_name="section_title", datatype=self._DataType.VARCHAR, max_length=256)
        schema.add_field(field_name="section_path", datatype=self._DataType.VARCHAR, max_length=512)
        schema.add_field(field_name="chunk_index", datatype=self._DataType.INT64)
        schema.add_field(field_name="chunk_kind", datatype=self._DataType.VARCHAR, max_length=64)
        schema.add_field(field_name="metric_tags", datatype=self._DataType.VARCHAR, max_length=512)
        schema.add_field(field_name="source_priority", datatype=self._DataType.INT64)
        schema.add_field(field_name="has_table", datatype=self._DataType.BOOL)
        schema.add_field(field_name="has_numbers", datatype=self._DataType.BOOL)
        schema.add_field(field_name="is_cross_page_candidate", datatype=self._DataType.BOOL)
        schema.add_field(field_name="table_group_id", datatype=self._DataType.VARCHAR, max_length=128)
        schema.add_field(field_name="text", datatype=self._DataType.VARCHAR, max_length=65535, enable_analyzer=True)
        schema.add_field(field_name="dense_embedding", datatype=self._DataType.FLOAT_VECTOR, dim=self.embedding_client.dimension)
        schema.add_field(field_name="sparse_embedding", datatype=self._DataType.SPARSE_FLOAT_VECTOR)
        schema.add_function(
            self._Function(
                name="text_bm25_emb",
                input_field_names=["text"],
                output_field_names=["sparse_embedding"],
                function_type=self._FunctionType.BM25,
            )
        )

        index_params = self.client.prepare_index_params()
        index_params.add_index(
            field_name="dense_embedding",
            index_name="dense_hnsw",
            index_type="HNSW",
            metric_type="COSINE",
            params={"M": 32, "efConstruction": 200},
        )
        index_params.add_index(
            field_name="sparse_embedding",
            index_name="sparse_bm25",
            index_type="SPARSE_INVERTED_INDEX",
            metric_type="BM25",
            params={"inverted_index_algo": "DAAT_MAXSCORE", "bm25_k1": 1.2, "bm25_b": 0.75},
        )
        self.client.create_collection(
            collection_name=self.settings.collection_name,
            schema=schema,
            index_params=index_params,
            consistency_level="Strong",
        )

    def upsert_rows(self, rows: list[dict[str, object]]) -> None:
        if not rows:
            return
        if hasattr(self.client, "upsert"):
            self.client.upsert(collection_name=self.settings.collection_name, data=rows)
            return
        self.client.insert(collection_name=self.settings.collection_name, data=rows)

    def delete_by_doc_ids(self, doc_ids: list[str]) -> int:
        normalized = [doc_id.strip() for doc_id in doc_ids if doc_id and doc_id.strip()]
        if not normalized:
            return 0

        total_deleted = 0
        for chunk in _chunk_values(normalized, size=50):
            quoted = ", ".join(f'"{_escape_milvus_string(value)}"' for value in chunk)
            expr = f"doc_id in [{quoted}]"
            result = self.client.delete(collection_name=self.settings.collection_name, filter=expr)
            total_deleted += int((result or {}).get("delete_count", (result or {}).get("deleted_count", 0)) or 0)
            LOGGER.info(
                "Deleted Milvus rows collection=%s expr=%s deleted_count=%s",
                self.settings.collection_name,
                expr,
                int((result or {}).get("delete_count", (result or {}).get("deleted_count", 0)) or 0),
            )
        return total_deleted

    def _ensure_database(self) -> None:
        try:
            databases = self.client.list_databases()
        except Exception:
            return
        if self.settings.db_name not in databases:
            self.client.create_database(db_name=self.settings.db_name)
        self.client.use_database(db_name=self.settings.db_name)


class MilvusHybridRetriever:
    def __init__(self, settings: MilvusSettings, *, embedding_client: OpenAIEmbeddingClient) -> None:
        try:
            from pymilvus import AnnSearchRequest, MilvusClient, WeightedRanker
        except ImportError as exc:
            raise RuntimeError("`pymilvus` is required for Milvus retrieval.") from exc
        self._AnnSearchRequest = AnnSearchRequest
        self._WeightedRanker = WeightedRanker
        self.client = MilvusClient(
            uri=settings.uri,
            user=settings.user or None,
            password=settings.password or None,
            token=settings.token or None,
            db_name=settings.db_name,
        )
        self.settings = settings
        self.embedding_client = embedding_client

    def retrieve(self, query: str) -> RetrievalResult:
        started_at = time.perf_counter()
        rewritten_query = rewrite_query(query)
        dense_vector = self.embedding_client.embed_query(rewritten_query)
        expr = build_milvus_expr(query)
        expected_banks = _extract_expected_banks(query)
        growth_compare = _is_growth_query(query) and len(expected_banks) >= 2
        summary_compare = _is_summary_request(query) and len(expected_banks) >= 2
        final_top_k = self.settings.top_k + 2 if (growth_compare or summary_compare) else self.settings.top_k
        if growth_compare:
            candidate_limit = max(final_top_k * 6, 24)
        elif summary_compare:
            candidate_limit = max(final_top_k * 5, 20)
        else:
            candidate_limit = max(final_top_k * 3, 10)
        result_limit = candidate_limit if len(expected_banks) >= 2 else final_top_k
        LOGGER.info(
            "Milvus retrieve start query=%s rewritten_query=%s top_k=%s dense_weight=%s sparse_weight=%s expr=%s",
            _truncate(query),
            _truncate(rewritten_query),
            final_top_k,
            self.settings.dense_weight,
            self.settings.sparse_weight,
            expr,
        )

        raw_hits = self._search_hits(
            dense_vector=dense_vector,
            rewritten_query=rewritten_query,
            expr=expr,
            candidate_limit=candidate_limit,
            result_limit=result_limit,
        )
        missing_banks = _missing_expected_banks(raw_hits, expected_banks)
        if missing_banks:
            LOGGER.info("Milvus supplementing missing banks=%s", missing_banks)
            supplemental_hits: list[object] = []
            for bank in missing_banks:
                supplemental_hits.extend(
                    self._search_hits(
                        dense_vector=dense_vector,
                        rewritten_query=rewritten_query,
                        expr=build_milvus_expr(query, banks=[bank]),
                        candidate_limit=candidate_limit,
                        result_limit=max(3, min(candidate_limit, final_top_k)),
                    )
                )
            raw_hits = _merge_hits_preserving_order(raw_hits, supplemental_hits)
        if _is_growth_query(query) and expected_banks:
            latest_year = _latest_requested_year(query)
            growth_hits: list[object] = []
            targeted_growth_query = (
                f"{rewritten_query} grew increased up key financial metrics revenue snapshot "
                "underlying profit before tax year over year"
            )
            for bank in expected_banks:
                growth_hits.extend(
                    self._search_hits(
                        dense_vector=dense_vector,
                        rewritten_query=targeted_growth_query,
                        expr=build_milvus_expr(
                            query,
                            banks=[bank],
                            years=[str(latest_year)] if latest_year is not None else None,
                        ),
                        candidate_limit=candidate_limit,
                        result_limit=max(4, min(candidate_limit, final_top_k + 1)),
                    )
                )
            raw_hits = _merge_hits_preserving_order(raw_hits, growth_hits)
        raw_hits = _dedupe_hits_by_text(raw_hits)
        raw_hits = _rerank_hits(query, raw_hits)
        hits = _rebalance_hits_for_expected_banks(
            raw_hits,
            expected_banks,
            top_k=final_top_k,
            min_per_bank=2 if growth_compare else 1,
        )
        if len(expected_banks) >= 2:
            LOGGER.info(
                "Milvus bank coverage expected=%s raw_banks=%s final_banks=%s",
                expected_banks,
                _summarize_hit_banks(raw_hits),
                _summarize_hit_banks(hits),
            )
        _log_hit_details(hits, limit=final_top_k)
        chunks = [self._to_retrieved_chunk(query, hit) for hit in hits]
        documents = self._to_documents(chunks)
        retrieval = RetrievalResult(query=query, documents=documents, strategy="milvus-hybrid-bm25-hnsw", chunks=chunks)
        LOGGER.info(
            "Milvus retrieve finished strategy=%s documents=%s chunks=%s elapsed_ms=%s top_sources=%s",
            retrieval.strategy,
            len(retrieval.documents),
            len(retrieval.chunks),
            int((time.perf_counter() - started_at) * 1000),
            _summarize_sources(retrieval),
        )
        LOGGER.info(
            "Milvus top_chunks=%s",
            _summarize_chunks(retrieval, limit=final_top_k),
        )
        return retrieval

    def _search_hits(
        self,
        *,
        dense_vector: list[float],
        rewritten_query: str,
        expr: str,
        candidate_limit: int,
        result_limit: int,
    ) -> list[object]:
        dense_request = self._AnnSearchRequest(
            data=[dense_vector],
            anns_field="dense_embedding",
            param={"metric_type": "COSINE", "params": {"ef": 128}},
            limit=candidate_limit,
            expr=expr,
        )
        sparse_request = self._AnnSearchRequest(
            data=[rewritten_query],
            anns_field="sparse_embedding",
            param={"metric_type": "BM25", "params": {}},
            limit=candidate_limit,
            expr=expr,
        )
        results = self.client.hybrid_search(
            **self._hybrid_search_kwargs(dense_request, sparse_request, limit=result_limit),
        )
        return results[0] if results else []

    def _hybrid_search_kwargs(self, dense_request: object, sparse_request: object, *, limit: int) -> dict[str, object]:
        kwargs: dict[str, object] = {
            "collection_name": self.settings.collection_name,
            "reqs": [dense_request, sparse_request],
            "limit": limit,
            "output_fields": [
                "chunk_id",
                "doc_id",
                "bank",
                "year",
                "report_type",
                "source_type",
                "source_path",
                "page_start",
                "page_end",
                "page_label",
                "section_title",
                "section_path",
                "chunk_index",
                "chunk_kind",
                "metric_tags",
                "source_priority",
                "has_table",
                "has_numbers",
                "is_cross_page_candidate",
                "table_group_id",
                "text",
            ],
        }
        ranker = self._WeightedRanker(self.settings.dense_weight, self.settings.sparse_weight)
        try:
            signature = inspect.signature(self.client.hybrid_search)
        except (TypeError, ValueError):
            kwargs["ranker"] = ranker
            return kwargs
        if "ranker" in signature.parameters:
            kwargs["ranker"] = ranker
        else:
            kwargs["rerank"] = ranker
        return kwargs

    def _to_retrieved_chunk(self, query: str, hit: object) -> RetrievedChunk:
        entity, score = _extract_hit_entity_and_score(hit)
        text = str(entity.get("text", ""))
        metric_tags = parse_metric_tags(entity.get("metric_tags", ""))
        return RetrievedChunk(
            chunk_id=str(entity.get("chunk_id", "")),
            doc_id=str(entity.get("doc_id", "")),
            bank=str(entity.get("bank", "Unknown")),
            year=str(entity.get("year", "unknown")),
            report_type=str(entity.get("report_type", "unknown")),
            source_type=str(entity.get("source_type", "unknown")),
            path=str(entity.get("source_path", "")),
            page_start=int(entity.get("page_start", 0) or 0),
            page_end=int(entity.get("page_end", 0) or 0),
            page_label=str(entity.get("page_label", "n/a")),
            section_title=str(entity.get("section_title", "")),
            chunk_kind=str(entity.get("chunk_kind", "text")),
            metric_tags=metric_tags,
            source_priority=int(entity.get("source_priority", 0) or 0),
            has_table=bool(entity.get("has_table", False)),
            has_numbers=bool(entity.get("has_numbers", False)),
            excerpt=make_excerpt(text, rewrite_query(query)),
            score=score,
        )

    @staticmethod
    def _to_documents(chunks: list[RetrievedChunk]) -> list[ReportDocument]:
        seen: set[str] = set()
        documents: list[ReportDocument] = []
        for chunk in chunks:
            if chunk.path in seen:
                continue
            seen.add(chunk.path)
            documents.append(
                ReportDocument(
                    doc_id=chunk.doc_id,
                    bank=chunk.bank,
                    year=chunk.year,
                    report_type=chunk.report_type,
                    source_type=chunk.source_type,
                    source_priority=chunk.source_priority,
                    path=Path(chunk.path),
                )
            )
        return documents


class MinerUMilvusIndexer:
    def __init__(
        self,
        *,
        report_catalog: ReportCatalog,
        mineru_loader: MinerUContentLoader,
        embedding_client: OpenAIEmbeddingClient,
        collection_manager: MilvusCollectionManager,
        parse_workers: int = 1,
    ) -> None:
        self.report_catalog = report_catalog
        self.mineru_loader = mineru_loader
        self.embedding_client = embedding_client
        self.collection_manager = collection_manager
        self.parse_workers = max(1, parse_workers)

    def rebuild(
        self,
        *,
        recreate_collection: bool = True,
        replace_existing_docs: bool = False,
        delete_only: bool = False,
    ) -> int:
        if self.mineru_loader.parser is not None:
            pdf_documents = [document for document in self.report_catalog.discover() if document.source_type == "pdf"]
            self.mineru_loader.parser.parse_documents(pdf_documents, max_workers=self.parse_workers)
        self.collection_manager.prepare_collection(recreate=recreate_collection)
        documents = [document for document in self.report_catalog.discover() if document.source_type == "pdf"]
        if not recreate_collection and (replace_existing_docs or delete_only):
            deleted = self.collection_manager.delete_by_doc_ids([document.doc_id for document in documents])
            LOGGER.info(
                "Milvus document cleanup finished replace_existing_docs=%s delete_only=%s doc_count=%s deleted_rows=%s",
                replace_existing_docs,
                delete_only,
                len(documents),
                deleted,
            )
        if delete_only:
            return 0
        total_rows = 0
        for document in documents:
            chunks = self.mineru_loader.load_chunks(document)
            if not chunks:
                continue
            vectors = self.embedding_client.embed_texts([chunk.text for chunk in chunks])
            rows: list[dict[str, object]] = []
            for chunk, vector in zip(chunks, vectors, strict=True):
                rows.append(
                    {
                        "chunk_id": chunk.chunk_id,
                        "doc_id": chunk.doc_id,
                        "bank": chunk.bank,
                        "year": int(chunk.year) if str(chunk.year).isdigit() else 0,
                        "report_type": chunk.report_type,
                        "source_type": chunk.source_type,
                        "file_name": chunk.file_name,
                        "source_path": chunk.source_path,
                        "page_start": chunk.page_start,
                        "page_end": chunk.page_end,
                        "page_label": chunk.page_label,
                        "section_title": chunk.section_title,
                        "section_path": " > ".join(chunk.section_path),
                        "chunk_index": chunk.chunk_index,
                        "chunk_kind": chunk.chunk_kind,
                        "metric_tags": ",".join(chunk.metric_tags),
                        "source_priority": chunk.source_priority,
                        "has_table": chunk.has_table,
                        "has_numbers": chunk.has_numbers,
                        "is_cross_page_candidate": chunk.is_cross_page_candidate,
                        "table_group_id": chunk.table_group_id,
                        "text": chunk.text,
                        "dense_embedding": vector,
                    }
                )
            self.collection_manager.upsert_rows(rows)
            total_rows += len(rows)
        return total_rows


def rewrite_query(query: str) -> str:
    rewritten = query
    lowered = query.lower()
    if "revenue" in lowered or "revenues" in lowered:
        rewritten += " operating income total revenue total revenues net of interest expense"
    if "net profit" in lowered or "profit" in lowered:
        rewritten += " net income reported profit profit attributable to ordinary shareholders profit before tax"
    if "growth" in lowered:
        rewritten += " change percentage year over year"
    return rewritten


def build_milvus_expr(
    query: str,
    *,
    banks: list[str] | None = None,
    years: list[str] | None = None,
) -> str:
    parts: list[str] = ['source_type == "pdf"']
    effective_banks = banks or _extract_expected_banks(query)
    if effective_banks:
        quoted = ", ".join(f'"{bank}"' for bank in effective_banks)
        parts.append(f"bank in [{quoted}]")
    effective_years = years or _extract_years(query)
    if effective_years:
        numeric_years = ", ".join(dict.fromkeys(effective_years))
        parts.append(f"year in [{numeric_years}]")
    return " and ".join(parts)


def _extract_expected_banks(query: str) -> list[str]:
    lowered = query.lower()
    banks: list[str] = []
    if "standard chartered" in lowered or re.search(r"(?<![a-z])sc(?![a-z])", lowered):
        banks.append("Standard Chartered")
    if "citi" in lowered or "citigroup" in lowered:
        banks.append("Citi")
    return banks


def _rebalance_hits_for_expected_banks(
    hits: list[object],
    expected_banks: list[str],
    *,
    top_k: int,
    min_per_bank: int = 1,
) -> list[object]:
    if len(expected_banks) < 2:
        return hits[:top_k]

    guaranteed_chunk_ids: list[str] = []
    guaranteed_chunk_id_set: set[str] = set()
    for bank in expected_banks:
        bank_hits_added = 0
        for hit in hits:
            entity, _ = _extract_hit_entity_and_score(hit)
            if str(entity.get("bank", "Unknown")) != bank:
                continue
            chunk_id = str(entity.get("chunk_id", ""))
            if not chunk_id or chunk_id in guaranteed_chunk_id_set:
                continue
            guaranteed_chunk_ids.append(chunk_id)
            guaranteed_chunk_id_set.add(chunk_id)
            bank_hits_added += 1
            if bank_hits_added >= min_per_bank:
                break

    if not guaranteed_chunk_ids:
        return hits[:top_k]

    selected: list[object] = []
    selected_chunk_ids: set[str] = set()
    for hit in hits:
        entity, _ = _extract_hit_entity_and_score(hit)
        chunk_id = str(entity.get("chunk_id", ""))
        if chunk_id in guaranteed_chunk_id_set and chunk_id not in selected_chunk_ids:
            selected.append(hit)
            selected_chunk_ids.add(chunk_id)
            if len(selected) >= top_k:
                return selected

    for hit in hits:
        entity, _ = _extract_hit_entity_and_score(hit)
        chunk_id = str(entity.get("chunk_id", ""))
        if chunk_id and chunk_id in selected_chunk_ids:
            continue
        selected.append(hit)
        if chunk_id:
            selected_chunk_ids.add(chunk_id)
        if len(selected) >= top_k:
            break
    return selected


def _missing_expected_banks(hits: list[object], expected_banks: list[str]) -> list[str]:
    found_banks = {
        str(entity.get("bank", "Unknown"))
        for hit in hits
        for entity, _ in [_extract_hit_entity_and_score(hit)]
        if str(entity.get("bank", "Unknown")) != "Unknown"
    }
    return [bank for bank in expected_banks if bank not in found_banks]


def _merge_hits_preserving_order(primary_hits: list[object], supplemental_hits: list[object]) -> list[object]:
    merged: list[object] = []
    seen_chunk_ids: set[str] = set()
    for hit in [*primary_hits, *supplemental_hits]:
        entity, _ = _extract_hit_entity_and_score(hit)
        chunk_id = str(entity.get("chunk_id", ""))
        if chunk_id and chunk_id in seen_chunk_ids:
            continue
        if chunk_id:
            seen_chunk_ids.add(chunk_id)
        merged.append(hit)
    return merged


def _dedupe_hits_by_text(hits: list[object]) -> list[object]:
    deduped: list[object] = []
    seen_signatures: set[str] = set()
    for hit in hits:
        entity, _ = _extract_hit_entity_and_score(hit)
        bank = str(entity.get("bank", "Unknown"))
        year = str(entity.get("year", "unknown"))
        text = _normalize_dedupe_text(str(entity.get("text", "")))
        if not text:
            deduped.append(hit)
            continue
        signature = f"{bank}|{year}|{text}"
        if signature in seen_signatures:
            continue
        seen_signatures.add(signature)
        deduped.append(hit)
    return deduped


def _normalize_dedupe_text(text: str, *, limit: int = 320) -> str:
    compact = re.sub(r"\s+", " ", text).strip().lower()
    return compact[:limit]


def _rerank_hits(query: str, hits: list[object]) -> list[object]:
    if not hits:
        return []

    desired_metrics = _extract_expected_metric_tags(query)
    explicit_years = _extract_years(query)
    summary_request = _is_summary_request(query)
    latest_year = None
    if _is_growth_query(query):
        latest_year = max((int(year) for year in explicit_years), default=_latest_numeric_year(hits))

    scored_hits: list[tuple[float, int, object]] = []
    for index, hit in enumerate(hits):
        entity, raw_score = _extract_hit_entity_and_score(hit)
        metric_tags = set(parse_metric_tags(entity.get("metric_tags", "")))
        text = str(entity.get("text", "")).lower()
        adjusted_score = raw_score

        metric_overlap = len(metric_tags & desired_metrics)
        adjusted_score += 0.12 * metric_overlap
        if desired_metrics and not metric_tags:
            adjusted_score -= 0.08 if summary_request else 0.03
        if summary_request:
            if metric_tags:
                adjusted_score += 0.10
            if _has_summary_signal(text):
                adjusted_score += 0.10
            if _looks_like_low_signal_summary_text(text):
                adjusted_score -= 0.18
            if _looks_like_definition_or_accounting_text(text):
                adjusted_score -= 0.14

        if "revenue" in desired_metrics and any(term in text for term in ("revenue", "revenues", "operating income")):
            adjusted_score += 0.06
        if "net_profit" in desired_metrics and any(
            term in text for term in ("net income", "net profit", "profit attributable", "profit before tax")
        ):
            adjusted_score += 0.06
        if _is_growth_query(query):
            if _has_growth_signal(text):
                adjusted_score += 0.16
            else:
                adjusted_score -= 0.06
            if _looks_like_definition_or_accounting_text(text):
                adjusted_score -= 0.12

        year_text = str(entity.get("year", ""))
        if latest_year is not None and year_text.isdigit():
            year_value = int(year_text)
            if year_value == latest_year:
                adjusted_score += 0.08
            elif year_value < latest_year:
                adjusted_score -= 0.02

        scored_hits.append((adjusted_score, -index, hit))

    scored_hits.sort(reverse=True)
    return [hit for _, _, hit in scored_hits]


def _extract_expected_metric_tags(query: str) -> set[str]:
    lowered = query.lower()
    metrics: set[str] = set()
    if any(token in lowered for token in ("revenue", "revenues", "income", "operating income", "营收", "收入")):
        metrics.add("revenue")
    if any(token in lowered for token in ("net profit", "profit", "net income", "净利润", "利润")):
        metrics.add("net_profit")
    if "cet1" in lowered:
        metrics.add("cet1")
    if "rote" in lowered:
        metrics.add("rote")
    if any(token in lowered for token in ("capital", "capital ratio", "risk-weighted assets", "资本")):
        metrics.add("capital")
    if any(token in lowered for token in ("asset quality", "credit impairment", "npl", "贷款质量", "不良贷款")):
        metrics.add("asset_quality")
    if any(token in lowered for token in ("total assets", "average assets", "总资产")):
        metrics.add("total_assets")
    if any(token in lowered for token in ("gross loans", "loans and advances", "loan book", "贷款", "贷款总额")):
        metrics.add("loans")
    if any(token in lowered for token in ("customer deposits", "deposit balances", "存款", "客户存款")):
        metrics.add("deposits")
    if any(token in lowered for token in ("dividend", "buyback", "shareholder return", "分红", "股东回报")):
        metrics.add("shareholder_return")
    if _is_summary_request(query):
        metrics.update(
            {
                "revenue",
                "net_profit",
                "cet1",
                "capital",
                "asset_quality",
                "total_assets",
                "loans",
                "deposits",
                "shareholder_return",
            }
        )
    return metrics


def _extract_years(query: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"\b20\d{2}\b", query)))


def _latest_requested_year(query: str) -> int | None:
    years = [int(year) for year in _extract_years(query)]
    return max(years) if years else None


def _latest_numeric_year(hits: list[object]) -> int | None:
    years = []
    for hit in hits:
        entity, _ = _extract_hit_entity_and_score(hit)
        year_text = str(entity.get("year", ""))
        if year_text.isdigit():
            years.append(int(year_text))
    return max(years) if years else None


def _is_growth_query(query: str) -> bool:
    lowered = query.lower()
    return any(token in lowered for token in ("growth", "year over year", "yoy", "同比", "增长", "增速"))


def _is_summary_request(query: str) -> bool:
    lowered = query.lower()
    return any(token in lowered for token in ("summary", "summarize", "annual report", "骞存姤", "鎶ュ憡", "鎬荤粨"))


def _has_growth_signal(text: str) -> bool:
    return any(
        token in text
        for token in (
            " grew ",
            " growth ",
            " increased ",
            " increase ",
            " up ",
            " yoy ",
            "year over year",
            "per cent",
            "%",
        )
    )


def _looks_like_definition_or_accounting_text(text: str) -> bool:
    noise_tokens = (
        "income taxes",
        "effective january",
        "non-gaap financial measure",
        "nim",
        "definition",
        "calculated as",
    )
    return any(token in text for token in noise_tokens)


def _has_summary_signal(text: str) -> bool:
    summary_tokens = (
        "executive summary",
        "financial summary",
        "financial highlights",
        "summary of selected financial data",
        "key performance indicators",
        "key financial metrics",
        "capital review",
        "credit impairment",
        "return on tangible equity",
        "cet1",
        "total assets",
        "loans and advances",
        "customer deposits",
        "dividend",
        "buyback",
    )
    return any(token in text for token in summary_tokens)


def _looks_like_low_signal_summary_text(text: str) -> bool:
    noise_tokens = (
        "related party transactions",
        "post balance sheet events",
        "unrecognized tax benefits",
        "consolidated statement of comprehensive income",
        "accounting policy",
        "amounts owed by subsidiary undertakings",
        "debt securities held by the company",
        "associate and joint ventures",
    )
    return any(token in text for token in noise_tokens)


def parse_metric_tags(raw: object) -> list[str]:
    if isinstance(raw, list):
        return [str(item) for item in raw]
    if isinstance(raw, str):
        return [item.strip() for item in raw.split(",") if item.strip()]
    return []


def make_excerpt(text: str, query: str, *, max_words: int = 45) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    if not compact:
        return ""
    focused_excerpt = _extract_financial_focus_excerpt(compact, query)
    if focused_excerpt:
        return focused_excerpt
    query_terms = {term for term in re.findall(r"[a-zA-Z0-9]+", query.lower()) if len(term) > 2}
    words = compact.split()
    for index, word in enumerate(words):
        normalized = re.sub(r"[^a-zA-Z0-9]", "", word.lower())
        if normalized in query_terms:
            start = max(0, index - 15)
            end = min(len(words), index + max_words - 15)
            return " ".join(words[start:end])
    return " ".join(words[:max_words])


def _extract_financial_focus_excerpt(text: str, query: str) -> str:
    lowered_query = query.lower()
    should_focus_numeric = _is_summary_request(query) or _is_growth_query(query) or any(
        token in lowered_query
        for token in (
            "compare",
            "comparison",
            "financial situation",
            "profitability",
            "revenue growth",
            "capital adequacy",
            "asset quality",
            "shareholder return",
        )
    )
    if not should_focus_numeric:
        return ""

    sentences = [part.strip() for part in re.split(r"(?<=[.;])\s+", text) if part.strip()]
    picked: list[str] = []
    for sentence in sentences:
        lowered = sentence.lower()
        if not _has_financial_number_sentence(lowered):
            continue
        if _looks_like_definition_or_accounting_text(lowered) or _looks_like_low_signal_summary_text(lowered):
            continue
        picked.append(sentence)
        if len(picked) >= 2:
            break
    return " ".join(picked)


def _has_financial_number_sentence(text: str) -> bool:
    has_number = bool(
        re.search(
            r"(\$ ?\d[\d.,]*|\d[\d.,]* ?%|\d[\d.,]* ?bps|\d[\d.,]* basis points|\d[\d.,]* (?:billion|million|bn|m))",
            text,
            flags=re.IGNORECASE,
        )
    )
    if not has_number:
        return False
    financial_tokens = (
        "revenue",
        "revenues",
        "income",
        "profit",
        "rote",
        "cet1",
        "capital",
        "cost of credit",
        "expenses",
        "dividend",
        "buyback",
        "operating leverage",
        "operating income",
    )
    return any(token in text for token in financial_tokens)


def _truncate(value: str, limit: int = 140) -> str:
    compact = re.sub(r"\s+", " ", value).strip()
    if len(compact) <= limit:
        return compact
    return compact[: limit - 3] + "..."


def _extract_hit_entity_and_score(hit: object) -> tuple[dict[str, object], float]:
    if isinstance(hit, dict):
        entity = hit.get("entity", hit)
        score = float(hit.get("distance", hit.get("score", 0.0)) or 0.0)
        return _coerce_entity_mapping(entity), score
    entity = getattr(hit, "entity", {}) or {}
    score = float(getattr(hit, "distance", getattr(hit, "score", 0.0)) or 0.0)
    return _coerce_entity_mapping(entity), score


def _coerce_entity_mapping(entity: object) -> dict[str, object]:
    if isinstance(entity, dict):
        return entity
    row_data = getattr(entity, "_row_data", None)
    if isinstance(row_data, dict):
        return row_data
    if hasattr(entity, "keys") and hasattr(entity, "get"):
        try:
            return {str(key): entity.get(key) for key in entity.keys()}
        except Exception:
            return {}
    try:
        return dict(entity)  # type: ignore[arg-type]
    except Exception:
        return {}


def _log_hit_details(hits: list[object], *, limit: int) -> None:
    if not hits:
        LOGGER.info("Milvus hit_details=none")
        return

    for index, hit in enumerate(hits[:limit], start=1):
        entity, score = _extract_hit_entity_and_score(hit)
        metric_tags = ",".join(parse_metric_tags(entity.get("metric_tags", ""))) or "-"
        LOGGER.info(
            "Milvus hit[%s] chunk_id=%s bank=%s year=%s page=%s section=%s kind=%s "
            "score=%.4f metrics=%s path=%s text=%s",
            index,
            str(entity.get("chunk_id", "")),
            str(entity.get("bank", "Unknown")),
            str(entity.get("year", "unknown")),
            str(entity.get("page_label", "n/a")),
            _truncate(str(entity.get("section_title", "")), limit=120),
            str(entity.get("chunk_kind", "text")),
            score,
            metric_tags,
            str(entity.get("source_path", "")),
            _truncate(str(entity.get("text", "")), limit=600),
        )


def _summarize_hit_banks(hits: list[object]) -> str:
    if not hits:
        return "none"

    banks: list[str] = []
    for hit in hits:
        entity, _ = _extract_hit_entity_and_score(hit)
        bank = str(entity.get("bank", "Unknown"))
        if bank not in banks:
            banks.append(bank)
    return ", ".join(banks)


def _summarize_sources(retrieval: RetrievalResult) -> str:
    top_chunks = retrieval.chunks[:3]
    if not top_chunks:
        return "none"
    return "; ".join(f"{chunk.bank} {chunk.year} {chunk.page_label}" for chunk in top_chunks)


def _summarize_chunks(retrieval: RetrievalResult, *, limit: int) -> str:
    top_chunks = retrieval.chunks[:limit]
    if not top_chunks:
        return "none"

    parts: list[str] = []
    for index, chunk in enumerate(top_chunks, start=1):
        metric_tags = ",".join(chunk.metric_tags) if chunk.metric_tags else "-"
        parts.append(
            f"{index}:{chunk.bank} {chunk.year} {chunk.page_label} "
            f"score={chunk.score:.4f} metrics={metric_tags}"
        )
    return " | ".join(parts)


def _chunk_values(values: list[str], *, size: int) -> list[list[str]]:
    return [values[index : index + size] for index in range(0, len(values), size)]


def _escape_milvus_string(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')
