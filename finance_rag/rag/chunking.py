from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
import re

try:
    from llama_index.core.node_parser import SentenceSplitter as _LISentenceSplitter
    _HAS_SENTENCE_SPLITTER = True
except ImportError:
    _HAS_SENTENCE_SPLITTER = False


METRIC_KEYWORDS: dict[str, tuple[str, ...]] = {
    "revenue": ("revenue", "revenues", "total revenues", "operating income"),
    "net_profit": (
        "net profit",
        "net income",
        "profit attributable",
        "profit attributable to ordinary shareholders",
        "citigroup net income",
    ),
    "profit_before_tax": (
        "profit before tax",
        "profit before taxation",
        "underlying profit before tax",
        "underlying profit before taxation",
    ),
    "operating_income": ("operating income",),
    "cet1": ("cet1", "common equity tier 1"),
    "rote": ("rote", "return on tangible equity"),
    "total_assets": ("total assets", "average assets", "balance sheet assets"),
    "loans": ("gross loans", "loans and advances", "loans and advances to customers", "customer loans", "loan book"),
    "deposits": ("customer deposits", "deposit balances", "customer accounts"),
    "capital": ("capital", "capital ratio", "risk-weighted assets", "rwa"),
    "asset_quality": (
        "asset quality",
        "credit impairment",
        "stage 3",
        "non-performing",
        "npl",
    ),
    "shareholder_return": ("dividend", "buyback", "share repurchase", "shareholder return"),
}

NOISE_PATTERNS: tuple[str, ...] = (
    "contents",
    "table of contents",
    "cautionary statement",
    "forward-looking statements",
)


@dataclass(slots=True)
class MinerUBlock:
    page_number: int
    block_type: str
    text: str
    section_title: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class FinancialChunk:
    chunk_id: str
    doc_id: str
    bank: str
    year: str
    report_type: str
    source_type: str
    file_name: str
    source_path: str
    page_start: int
    page_end: int
    page_label: str
    section_title: str
    section_path: list[str]
    chunk_index: int
    chunk_kind: str
    metric_tags: list[str]
    source_priority: int
    has_table: bool
    has_numbers: bool
    text: str
    is_cross_page_candidate: bool = False
    table_group_id: str = ""

    @property
    def metadata(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "doc_id": self.doc_id,
            "bank": self.bank,
            "year": self.year,
            "report_type": self.report_type,
            "source_type": self.source_type,
            "file_name": self.file_name,
            "path": self.source_path,
            "source_path": self.source_path,
            "page_start": self.page_start,
            "page_end": self.page_end,
            "page_label": self.page_label,
            "section_title": self.section_title,
            "section_path": self.section_path,
            "chunk_index": self.chunk_index,
            "chunk_kind": self.chunk_kind,
            "metric_tags": self.metric_tags,
            "source_priority": self.source_priority,
            "has_table": self.has_table,
            "has_numbers": self.has_numbers,
            "is_cross_page_candidate": self.is_cross_page_candidate,
            "table_group_id": self.table_group_id,
        }

    def to_llama_document(self, document_cls: type[object]) -> object:
        return document_cls(text=self.text, metadata=self.metadata)


class FinancialChunkBuilder:
    def __init__(self, *, chunk_size: int = 800, chunk_overlap: int = 120) -> None:
        self.chunk_size = max(200, chunk_size)
        self.chunk_overlap = max(0, min(chunk_overlap, self.chunk_size // 2))
        if _HAS_SENTENCE_SPLITTER:
            self._sentence_splitter = _LISentenceSplitter(
                chunk_size=self.chunk_size,
                chunk_overlap=self.chunk_overlap,
            )
        else:
            self._sentence_splitter = None

    def build_from_pdf_pages(self, document: Any, pages: list[str]) -> list[FinancialChunk]:
        chunks: list[FinancialChunk] = []
        for page_number, raw_page in enumerate(pages, start=1):
            cleaned_page = clean_extracted_text(raw_page)
            if not cleaned_page:
                continue
            section_title = infer_section_title(cleaned_page)
            chunk_kind = infer_chunk_kind(cleaned_page)
            page_chunks = self._split_text(cleaned_page)
            for chunk_index, chunk_text in enumerate(page_chunks, start=1):
                chunks.append(
                    self._build_chunk(
                        document=document,
                        text=chunk_text,
                        page_start=page_number,
                        page_end=page_number,
                        section_title=section_title,
                        chunk_index=chunk_index,
                        chunk_kind=chunk_kind,
                    )
                )
        return chunks

    def build_from_mineru_blocks(self, document: Any, blocks: list[MinerUBlock]) -> list[FinancialChunk]:
        ordered_blocks = sorted(blocks, key=lambda item: (item.page_number, item.metadata.get("order", 0)))
        chunks: list[FinancialChunk] = []
        section_title = ""
        text_buffer: list[str] = []
        text_page_start: int | None = None
        text_page_end: int | None = None
        chunk_index = 0

        def flush_text_buffer() -> None:
            nonlocal text_buffer, text_page_start, text_page_end, chunk_index
            if not text_buffer:
                return
            merged = clean_extracted_text("\n\n".join(text_buffer))
            if not merged:
                text_buffer = []
                text_page_start = None
                text_page_end = None
                return
            for text_part in self._split_text(merged):
                chunk_index += 1
                chunks.append(
                    self._build_chunk(
                        document=document,
                        text=text_part,
                        page_start=text_page_start or 1,
                        page_end=text_page_end or text_page_start or 1,
                        section_title=section_title,
                        chunk_index=chunk_index,
                        chunk_kind="mixed" if "\n-" in text_part else "text",
                    )
                )
            text_buffer = []
            text_page_start = None
            text_page_end = None

        index = 0
        while index < len(ordered_blocks):
            block = ordered_blocks[index]
            block_type = normalize_block_type(block.block_type)
            block_text = clean_extracted_text(block.text)
            if not block_text or is_noise_block(block_text, block_type):
                index += 1
                continue
            if block_type == "title":
                flush_text_buffer()
                section_title = block_text or section_title
                index += 1
                continue

            if block_type in {"text", "list"}:
                if text_buffer and text_page_end is not None and block.page_number != text_page_end:
                    flush_text_buffer()
                if text_page_start is None:
                    text_page_start = block.page_number
                text_page_end = block.page_number
                text_buffer.append(block_text)
                index += 1
                continue

            if block_type in {"table", "table_caption", "table_footnote"}:
                flush_text_buffer()
                table_parts: list[str] = []
                page_start = block.page_number
                page_end = block.page_number
                table_group_id = f"{document.doc_id}:p{page_start:03d}:table:{chunk_index + 1:02d}"
                while index < len(ordered_blocks):
                    current = ordered_blocks[index]
                    current_type = normalize_block_type(current.block_type)
                    if current_type not in {"table", "table_caption", "table_footnote"}:
                        break
                    current_text = clean_extracted_text(current.text)
                    if current_text and not is_noise_block(current_text, current_type):
                        table_parts.append(current_text)
                    page_end = current.page_number
                    index += 1
                merged_table = clean_extracted_text("\n\n".join(table_parts))
                if not merged_table:
                    continue
                chunk_index += 1
                chunks.append(
                    self._build_chunk(
                        document=document,
                        text=merged_table,
                        page_start=page_start,
                        page_end=page_end,
                        section_title=section_title,
                        chunk_index=chunk_index,
                        chunk_kind="table_with_notes",
                        table_group_id=table_group_id,
                        is_cross_page_candidate=page_start != page_end,
                    )
                )
                continue

            index += 1

        flush_text_buffer()
        return chunks

    def _build_chunk(
        self,
        *,
        document: Any,
        text: str,
        page_start: int,
        page_end: int,
        section_title: str,
        chunk_index: int,
        chunk_kind: str,
        table_group_id: str = "",
        is_cross_page_candidate: bool = False,
    ) -> FinancialChunk:
        page_label = f"page {page_start}" if page_start == page_end else f"pages {page_start}-{page_end}"
        metric_tags = detect_metric_tags(text)
        has_table = chunk_kind in {"table", "table_with_notes"} or looks_like_table(text)
        has_numbers = bool(re.search(r"\d", text))
        clean_section_title = section_title.strip()
        section_path = [clean_section_title] if clean_section_title else []
        return FinancialChunk(
            chunk_id=f"{document.doc_id}:p{page_start:03d}-{page_end:03d}:{chunk_index:02d}",
            doc_id=document.doc_id,
            bank=document.bank,
            year=document.year,
            report_type=document.report_type,
            source_type=document.source_type,
            file_name=document.path.name,
            source_path=str(document.path),
            page_start=page_start,
            page_end=page_end,
            page_label=page_label,
            section_title=clean_section_title,
            section_path=section_path,
            chunk_index=chunk_index,
            chunk_kind=chunk_kind,
            metric_tags=metric_tags,
            source_priority=document.source_priority,
            has_table=has_table,
            has_numbers=has_numbers,
            text=text,
            table_group_id=table_group_id,
            is_cross_page_candidate=is_cross_page_candidate,
        )

    def _split_text(self, text: str) -> list[str]:
        compact = clean_extracted_text(text)
        if not compact:
            return []
        return self._split_recursive(compact, separators=["\n\n", "\n", ". ", "; ", ", ", " "])

    def _split_recursive(self, text: str, *, separators: list[str]) -> list[str]:
        words = text.split()
        if len(words) <= self.chunk_size:
            return [text.strip()]
        if not separators:
            return self._split_word_window(words)

        separator = separators[0]
        parts = self._split_on_separator(text, separator)
        if len(parts) <= 1:
            return self._split_recursive(text, separators=separators[1:])

        grouped: list[str] = []
        buffer = ""
        for part in parts:
            candidate = part.strip()
            if not candidate:
                continue
            merged = candidate if not buffer else f"{buffer}{separator}{candidate}"
            if len(merged.split()) <= self.chunk_size:
                buffer = merged
                continue
            if buffer:
                grouped.extend(self._split_recursive(buffer, separators=separators[1:]))
                buffer = candidate
            else:
                grouped.extend(self._split_recursive(candidate, separators=separators[1:]))
                buffer = ""
        if buffer:
            grouped.extend(self._split_recursive(buffer, separators=separators[1:]))

        deduped: list[str] = []
        for item in grouped:
            cleaned = item.strip()
            if cleaned:
                deduped.append(cleaned)
        return deduped

    def _split_word_window(self, words: list[str]) -> list[str]:
        chunks: list[str] = []
        start = 0
        while start < len(words):
            end = min(start + self.chunk_size, len(words))
            piece = " ".join(words[start:end]).strip()
            if piece:
                chunks.append(piece)
            if end >= len(words):
                break
            start = max(end - self.chunk_overlap, start + 1)
        return chunks

    @staticmethod
    def _split_on_separator(text: str, separator: str) -> list[str]:
        if separator == " ":
            return text.split()
        return text.split(separator)


def clean_extracted_text(text: str) -> str:
    normalized = (
        text.replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\u2022", " ")
        .replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\xa0", " ")
    )
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in normalized.split("\n")]
    kept_lines = [line for line in lines if line]
    compact = "\n".join(kept_lines)
    compact = compact.encode("ascii", "ignore").decode("ascii")
    compact = re.sub(r"\n{3,}", "\n\n", compact)
    return compact.strip()


def infer_section_title(text: str) -> str:
    for line in text.splitlines()[:4]:
        candidate = line.strip()
        if not candidate:
            continue
        if len(candidate) > 120:
            continue
        if candidate.lower() in NOISE_PATTERNS:
            continue
        alpha_chars = sum(char.isalpha() for char in candidate)
        if alpha_chars < max(4, len(candidate) // 3):
            continue
        return candidate
    return ""


def infer_chunk_kind(text: str) -> str:
    if looks_like_table(text):
        return "table"
    if re.search(r"(?m)^\s*[-*]\s+", text):
        return "mixed"
    return "text"


def looks_like_table(text: str) -> bool:
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return False
    digit_heavy_lines = 0
    for line in lines[:12]:
        number_count = len(re.findall(r"\d", line))
        multi_space = len(re.findall(r" {2,}", line))
        if number_count >= 4 or multi_space >= 2:
            digit_heavy_lines += 1
    return digit_heavy_lines >= 2


def detect_metric_tags(text: str) -> list[str]:
    lowered = text.lower()
    tags: list[str] = []
    for tag, phrases in METRIC_KEYWORDS.items():
        if any(phrase in lowered for phrase in phrases):
            tags.append(tag)
    return tags


def is_noise_block(text: str, block_type: str = "") -> bool:
    lowered = text.lower().strip()
    if not lowered:
        return True
    if block_type == "title" and lowered in NOISE_PATTERNS:
        return True
    if lowered in NOISE_PATTERNS:
        return True
    if re.fullmatch(r"page\s+\d+(\s+of\s+\d+)?", lowered):
        return True
    if re.fullmatch(r"\d{1,4}", lowered):
        return True
    if "www." in lowered and len(lowered.split()) <= 6:
        return True
    if "annual report" in lowered and len(lowered.split()) <= 5 and block_type != "title":
        return True
    return False


def normalize_block_type(block_type: str) -> str:
    lowered = (block_type or "").strip().lower()
    mapping = {
        "text": "text",
        "paragraph": "text",
        "plain_text": "text",
        "title": "title",
        "heading": "title",
        "list": "list",
        "list_item": "list",
        "table": "table",
        "table_caption": "table_caption",
        "caption": "table_caption",
        "table_footnote": "table_footnote",
        "footnote": "table_footnote",
    }
    return mapping.get(lowered, lowered or "text")


def extract_text_from_mineru_item(item: dict[str, Any]) -> str:
    for key in ("text", "content", "md_content", "markdown", "latex"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    lines = item.get("lines")
    if isinstance(lines, list):
        joined = "\n".join(str(line).strip() for line in lines if str(line).strip())
        if joined:
            return joined
    return ""
