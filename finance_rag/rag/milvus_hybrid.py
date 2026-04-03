from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

from .catalog import ReportCatalog, ReportDocument
from .chunking import detect_metric_tags
from .embeddings import OpenAIEmbeddingClient
from .mineru_loader import MinerUContentLoader
from .retriever import RetrievedChunk, RetrievalResult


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

    def recreate_collection(self) -> None:
        self._ensure_database()
        if self.client.has_collection(collection_name=self.settings.collection_name):
            self.client.drop_collection(collection_name=self.settings.collection_name)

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
        self.client.insert(collection_name=self.settings.collection_name, data=rows)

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
        rewritten_query = rewrite_query(query)
        dense_vector = self.embedding_client.embed_query(rewritten_query)
        expr = build_milvus_expr(query)

        dense_request = self._AnnSearchRequest(
            data=[dense_vector],
            anns_field="dense_embedding",
            param={"metric_type": "COSINE", "params": {"ef": 128}},
            limit=max(self.settings.top_k * 3, 10),
            expr=expr,
        )
        sparse_request = self._AnnSearchRequest(
            data=[rewritten_query],
            anns_field="sparse_embedding",
            param={"metric_type": "BM25", "params": {}},
            limit=max(self.settings.top_k * 3, 10),
            expr=expr,
        )
        results = self.client.hybrid_search(
            collection_name=self.settings.collection_name,
            reqs=[dense_request, sparse_request],
            rerank=self._WeightedRanker(self.settings.dense_weight, self.settings.sparse_weight),
            limit=self.settings.top_k,
            output_fields=[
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
        )
        hits = results[0] if results else []
        chunks = [self._to_retrieved_chunk(query, hit) for hit in hits]
        documents = self._to_documents(chunks)
        return RetrievalResult(query=query, documents=documents, strategy="milvus-hybrid-bm25-hnsw", chunks=chunks)

    def _to_retrieved_chunk(self, query: str, hit: object) -> RetrievedChunk:
        if isinstance(hit, dict):
            entity = hit.get("entity", hit)
            score = float(hit.get("distance", hit.get("score", 0.0)) or 0.0)
        else:
            entity = getattr(hit, "entity", {}) or {}
            score = float(getattr(hit, "distance", getattr(hit, "score", 0.0)) or 0.0)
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

    def rebuild(self) -> int:
        if self.mineru_loader.parser is not None:
            pdf_documents = [document for document in self.report_catalog.discover() if document.source_type == "pdf"]
            self.mineru_loader.parser.parse_documents(pdf_documents, max_workers=self.parse_workers)
        self.collection_manager.recreate_collection()
        total_rows = 0
        for document in self.report_catalog.discover():
            if document.source_type != "pdf":
                continue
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
        rewritten += " operating income total revenues net of interest expense"
    if "net profit" in lowered or "profit" in lowered:
        rewritten += " net income profit attributable ordinary shareholders Citigroup net income"
    if "growth" in lowered:
        rewritten += " change percentage year over year"
    return rewritten


def build_milvus_expr(query: str) -> str:
    parts: list[str] = ['source_type == "pdf"']
    banks: list[str] = []
    lowered = query.lower()
    if "standard chartered" in lowered:
        banks.append("Standard Chartered")
    if "citi" in lowered or "citigroup" in lowered:
        banks.append("Citi")
    if banks:
        quoted = ", ".join(f'"{bank}"' for bank in banks)
        parts.append(f"bank in [{quoted}]")
    years = re.findall(r"\b20\d{2}\b", query)
    if years:
        numeric_years = ", ".join(years)
        parts.append(f"year in [{numeric_years}]")
    return " and ".join(parts)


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
    query_terms = {term for term in re.findall(r"[a-zA-Z0-9]+", query.lower()) if len(term) > 2}
    words = compact.split()
    for index, word in enumerate(words):
        normalized = re.sub(r"[^a-zA-Z0-9]", "", word.lower())
        if normalized in query_terms:
            start = max(0, index - 15)
            end = min(len(words), index + max_words - 15)
            return " ".join(words[start:end])
    return " ".join(words[:max_words])
