from __future__ import annotations

from pathlib import Path
import json
import os
import re

from .catalog import ReportCatalog, ReportDocument
from .chunking import FinancialChunkBuilder, detect_metric_tags
from .mineru_loader import MinerUContentLoader
from .retriever import RetrievedChunk, RetrievalResult


class LlamaIndexRetrieverAdapter:
    """Legacy local retriever that reads MinerU outputs and optionally builds a local vector index.

    The primary production path for this project is now:
    MinerU -> OpenAI text embedding -> Milvus hybrid retrieval.
    This adapter remains as a local compatibility layer and intentionally does not parse PDFs with pypdf.
    """

    CACHE_VERSION = 1

    def __init__(
        self,
        reports_dir: Path,
        *,
        top_k: int = 5,
        chunk_size: int = 800,
        chunk_overlap: int = 120,
        mineru_dir: Path | None = None,
    ) -> None:
        self.catalog = ReportCatalog(reports_dir)
        self.top_k = top_k
        self.cache_dir = reports_dir.parent / "index_cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.chunk_builder = FinancialChunkBuilder(chunk_size=chunk_size, chunk_overlap=chunk_overlap)
        self.mineru_loader = MinerUContentLoader(mineru_dir or reports_dir.parent / "mineru", chunk_builder=self.chunk_builder)
        self._source_cache: dict[str, list[object]] = {}
        self._nodes: list[object] = []
        self._documents: list[ReportDocument] = []
        self._vector_index: object | None = None
        self._Document = None
        self._VectorStoreIndex = None

        if os.getenv("OPENAI_API_KEY"):
            try:
                from llama_index.core import Document, VectorStoreIndex
            except Exception:
                pass
            else:
                self._Document = Document
                self._VectorStoreIndex = VectorStoreIndex

    def retrieve(self, query: str) -> RetrievalResult:
        self._ensure_index(query)
        if self._vector_index is not None:
            try:
                return self._vector_retrieve(query)
            except Exception:
                pass
        return self._lexical_retrieve(query)

    def _ensure_index(self, query: str) -> None:
        documents = self._select_documents(query)
        source_docs: list[object] = []
        for document in documents:
            source_docs.extend(self._load_document(document))
        self._nodes = source_docs
        self._documents = documents
        self._vector_index = None
        if self._VectorStoreIndex is not None and self._nodes:
            self._vector_index = self._VectorStoreIndex(self._nodes)

    def _select_documents(self, query: str) -> list[ReportDocument]:
        discovered = [doc for doc in self.catalog.discover() if doc.source_type == "pdf"]
        lowered = query.lower()
        scored: list[tuple[int, ReportDocument]] = []
        for document in discovered:
            score = 0
            if document.bank.lower() in lowered:
                score += 3
            if document.year in lowered:
                score += 2
            if document.report_type == "10k" and "10-k" in lowered:
                score += 1
            if detect_metric_tags(lowered):
                score += 1
            scored.append((score, document))
        ranked = [item[1] for item in sorted(scored, key=lambda item: (-item[0], item[1].path.name))]
        non_zero = [doc for score, doc in sorted(scored, key=lambda item: (-item[0], item[1].path.name)) if score > 0]
        return non_zero[:4] if non_zero else ranked[:2]

    def _load_document(self, document: ReportDocument) -> list[object]:
        cache_key = str(document.path)
        if cache_key in self._source_cache:
            return self._source_cache[cache_key]

        cached = self._read_cache(document)
        if cached is not None:
            self._source_cache[cache_key] = cached
            return cached

        if self._Document is None:
            return []
        chunks = self.mineru_loader.load_chunks(document)
        docs = [chunk.to_llama_document(self._Document) for chunk in chunks]
        self._write_cache(document, docs)
        self._source_cache[cache_key] = docs
        return docs

    def _vector_retrieve(self, query: str) -> RetrievalResult:
        retriever = self._vector_index.as_retriever(similarity_top_k=self.top_k)
        node_with_scores = retriever.retrieve(rewrite_query(query))
        chunks = [self._chunk_from_node(query, item) for item in node_with_scores]
        return RetrievalResult(
            query=query,
            documents=self._unique_documents_from_chunks(chunks),
            strategy="mineru-llamaindex-vector",
            chunks=chunks,
        )

    def _lexical_retrieve(self, query: str) -> RetrievalResult:
        query_terms = {token for token in re.findall(r"[a-zA-Z0-9]+", rewrite_query(query).lower()) if len(token) > 1}
        scored: list[RetrievedChunk] = []
        for node in self._nodes:
            text = getattr(node, "text", "") or ""
            metadata = getattr(node, "metadata", {}) or {}
            text_terms = {token for token in re.findall(r"[a-zA-Z0-9]+", text.lower()) if len(token) > 1}
            overlap = len(query_terms & text_terms)
            overlap += self._metadata_bonus(metadata, query)
            if overlap <= 0:
                continue
            scored.append(
                RetrievedChunk(
                    chunk_id=str(metadata.get("chunk_id", "")),
                    doc_id=str(metadata.get("doc_id", "")),
                    bank=str(metadata.get("bank", "Unknown")),
                    year=str(metadata.get("year", "unknown")),
                    report_type=str(metadata.get("report_type", "unknown")),
                    source_type=str(metadata.get("source_type", "unknown")),
                    path=str(metadata.get("path", "")),
                    page_start=int(metadata.get("page_start", 0) or 0),
                    page_end=int(metadata.get("page_end", 0) or 0),
                    page_label=str(metadata.get("page_label", "n/a")),
                    section_title=str(metadata.get("section_title", "")),
                    chunk_kind=str(metadata.get("chunk_kind", "text")),
                    metric_tags=[str(item) for item in metadata.get("metric_tags", []) or []],
                    source_priority=int(metadata.get("source_priority", 0) or 0),
                    has_table=bool(metadata.get("has_table", False)),
                    has_numbers=bool(metadata.get("has_numbers", False)),
                    excerpt=self._make_excerpt(text, query_terms),
                    score=float(overlap),
                )
            )
        ranked = sorted(scored, key=lambda item: (-item.score, item.bank, item.year, item.page_label))[: self.top_k]
        return RetrievalResult(
            query=query,
            documents=self._unique_documents_from_chunks(ranked),
            strategy="mineru-lexical-fallback",
            chunks=ranked,
        )

    def _read_cache(self, document: ReportDocument) -> list[object] | None:
        if self._Document is None:
            return None
        cache_path = self._cache_path(document)
        if not cache_path.exists():
            return None
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            return None
        if payload.get("cache_version") != self.CACHE_VERSION:
            return None
        docs: list[object] = []
        for item in payload.get("chunks", []):
            docs.append(self._Document(text=item["text"], metadata=item["metadata"]))
        return docs

    def _write_cache(self, document: ReportDocument, docs: list[object]) -> None:
        cache_path = self._cache_path(document)
        payload = {
            "cache_version": self.CACHE_VERSION,
            "source_path": str(document.path),
            "chunks": [
                {"text": getattr(doc, "text", ""), "metadata": getattr(doc, "metadata", {}) or {}}
                for doc in docs
            ],
        }
        cache_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def _cache_path(self, document: ReportDocument) -> Path:
        safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", document.path.name)
        return self.cache_dir / f"{safe_name}.mineru.json"

    @staticmethod
    def _metadata_bonus(metadata: dict[str, object], query: str) -> int:
        score = 0
        lowered = query.lower()
        bank = str(metadata.get("bank", "")).lower()
        year = str(metadata.get("year", ""))
        tags = [str(item) for item in metadata.get("metric_tags", []) or []]
        if bank and bank in lowered:
            score += 3
        if year and year in lowered:
            score += 2
        if any(tag in {"revenue", "net_profit", "capital", "asset_quality"} for tag in tags):
            score += 1
        if metadata.get("has_table"):
            score += 1
        return score

    @staticmethod
    def _make_excerpt(text: str, query_terms: set[str]) -> str:
        compact = re.sub(r"\s+", " ", text).strip()
        if not compact:
            return ""
        words = compact.split()
        for index, word in enumerate(words):
            normalized = re.sub(r"[^a-zA-Z0-9]", "", word.lower())
            if normalized in query_terms:
                start = max(index - 20, 0)
                end = min(index + 25, len(words))
                return " ".join(words[start:end])
        return compact[:280]

    def _chunk_from_node(self, query: str, node_with_score: object) -> RetrievedChunk:
        node = getattr(node_with_score, "node", node_with_score)
        score = float(getattr(node_with_score, "score", 0.0) or 0.0)
        metadata = getattr(node, "metadata", {}) or {}
        text = getattr(node, "text", "") or ""
        return RetrievedChunk(
            chunk_id=str(metadata.get("chunk_id", "")),
            doc_id=str(metadata.get("doc_id", "")),
            bank=str(metadata.get("bank", "Unknown")),
            year=str(metadata.get("year", "unknown")),
            report_type=str(metadata.get("report_type", "unknown")),
            source_type=str(metadata.get("source_type", "unknown")),
            path=str(metadata.get("path", "")),
            page_start=int(metadata.get("page_start", 0) or 0),
            page_end=int(metadata.get("page_end", 0) or 0),
            page_label=str(metadata.get("page_label", "n/a")),
            section_title=str(metadata.get("section_title", "")),
            chunk_kind=str(metadata.get("chunk_kind", "text")),
            metric_tags=[str(item) for item in metadata.get("metric_tags", []) or []],
            source_priority=int(metadata.get("source_priority", 0) or 0),
            has_table=bool(metadata.get("has_table", False)),
            has_numbers=bool(metadata.get("has_numbers", False)),
            excerpt=self._make_excerpt(text, {token for token in re.findall(r"[a-zA-Z0-9]+", query.lower())}),
            score=score,
        )

    @staticmethod
    def _unique_documents_from_chunks(chunks: list[RetrievedChunk]) -> list[ReportDocument]:
        seen: set[str] = set()
        documents: list[ReportDocument] = []
        for chunk in chunks:
            if chunk.path in seen:
                continue
            seen.add(chunk.path)
            documents.append(
                ReportDocument(
                    doc_id=chunk.doc_id or Path(chunk.path).stem,
                    bank=chunk.bank,
                    year=chunk.year,
                    report_type=chunk.report_type,
                    source_type=chunk.source_type,
                    source_priority=chunk.source_priority,
                    path=Path(chunk.path),
                )
            )
        return documents


def rewrite_query(query: str) -> str:
    lowered = query.lower()
    rewritten = query
    if "revenue" in lowered or "revenues" in lowered:
        rewritten += " operating income total revenues net of interest expense"
    if "net profit" in lowered or "profit" in lowered:
        rewritten += " net income profit attributable ordinary shareholders Citigroup net income"
    if "growth" in lowered:
        rewritten += " change percentage year over year"
    return rewritten

