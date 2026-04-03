from __future__ import annotations

from dataclasses import dataclass
import re

from .catalog import ReportCatalog, ReportDocument


@dataclass(slots=True)
class RetrievedChunk:
    chunk_id: str
    doc_id: str
    bank: str
    year: str
    report_type: str
    source_type: str
    path: str
    page_start: int
    page_end: int
    page_label: str
    section_title: str
    chunk_kind: str
    metric_tags: list[str]
    source_priority: int
    has_table: bool
    has_numbers: bool
    excerpt: str
    score: float


@dataclass(slots=True)
class RetrievalResult:
    query: str
    documents: list[ReportDocument]
    strategy: str
    chunks: list[RetrievedChunk]


class ReportRetriever:
    """Local fallback retriever based on file metadata.

    This keeps the app runnable before a real LlamaIndex retriever is wired in.
    """

    def __init__(self, catalog: ReportCatalog) -> None:
        self.catalog = catalog

    def retrieve(self, query: str) -> RetrievalResult:
        documents = self.catalog.discover()
        lowered = query.lower()

        scored: list[tuple[int, ReportDocument]] = []
        for document in documents:
            score = 0
            bank_name = document.bank.lower()
            if bank_name != "unknown" and bank_name in lowered:
                score += 3
            if document.year in lowered:
                score += 2
            if "annual report" in lowered and document.source_type in {"pdf", "html"}:
                score += 1
            if "2025" in lowered and document.year == "2025":
                score += 1
            if "2024" in lowered and document.year == "2024":
                score += 1
            scored.append((score, document))

        ranked = [item[1] for item in sorted(scored, key=lambda item: (-item[0], item[1].path.name))]
        non_zero = [doc for score, doc in sorted(scored, key=lambda item: (-item[0], item[1].path.name)) if score > 0]
        selected = non_zero[:4] if non_zero else ranked[:4]
        chunks = [
            RetrievedChunk(
                chunk_id=f"{document.doc_id}:fallback",
                doc_id=document.doc_id,
                bank=document.bank,
                year=document.year,
                report_type=document.report_type,
                source_type=document.source_type,
                path=str(document.path),
                page_start=0,
                page_end=0,
                page_label="n/a",
                section_title="",
                chunk_kind="document",
                metric_tags=[],
                source_priority=document.source_priority,
                has_table=False,
                has_numbers=False,
                excerpt=self._build_excerpt(query, document),
                score=0.0,
            )
            for document in selected
        ]
        return RetrievalResult(
            query=query,
            documents=selected,
            strategy="local-metadata-fallback",
            chunks=chunks,
        )

    @staticmethod
    def _build_excerpt(query: str, document: ReportDocument) -> str:
        compact_query = re.sub(r"\s+", " ", query).strip()
        return f"Fallback match for '{compact_query}' from {document.bank} {document.year}."
