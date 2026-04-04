from __future__ import annotations

from pathlib import Path
import json

from .catalog import ReportDocument
from .chunking import FinancialChunk, FinancialChunkBuilder, MinerUBlock, extract_text_from_mineru_item, normalize_block_type
from .mineru_parser import MinerUPdfParser


class MinerUContentLoader:
    def __init__(
        self,
        mineru_dir: Path,
        *,
        chunk_builder: FinancialChunkBuilder,
        parser: MinerUPdfParser | None = None,
    ) -> None:
        self.mineru_dir = mineru_dir
        self.chunk_builder = chunk_builder
        self.parser = parser

    def load_chunks(self, document: ReportDocument) -> list[FinancialChunk]:
        content_path = self._resolve_content_path(document)
        if content_path is None and self.parser is not None:
            content_path = self.parser.ensure_parsed(document)
        if content_path is None:
            return []

        try:
            payload = json.loads(content_path.read_text(encoding="utf-8"))
        except Exception:
            return []

        items = self._extract_items(payload)
        blocks: list[MinerUBlock] = []
        for order, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            block_type = normalize_block_type(
                str(item.get("type") or item.get("category_type") or item.get("block_type") or "text")
            )
            text = extract_text_from_mineru_item(item)
            if not text.strip():
                continue
            page_number = self._parse_page_number(item)
            section_title = str(item.get("section_title") or "").strip()
            blocks.append(
                MinerUBlock(
                    page_number=page_number,
                    block_type=block_type,
                    text=text,
                    section_title=section_title,
                    metadata={"order": order},
                )
            )
        return self.chunk_builder.build_from_mineru_blocks(document, blocks)

    def _resolve_content_path(self, document: ReportDocument) -> Path | None:
        candidates = [
            self.mineru_dir / document.doc_id / "content_list.json",
            self.mineru_dir / document.path.stem / "content_list.json",
            self.mineru_dir / document.path.stem / "txt" / f"{document.path.stem}_content_list.json",
            self.mineru_dir / document.path.stem / "txt" / f"{document.path.stem}_content_list_v2.json",
            self.mineru_dir / document.doc_id / "txt" / f"{document.path.stem}_content_list.json",
            self.mineru_dir / document.doc_id / "txt" / f"{document.path.stem}_content_list_v2.json",
            self.mineru_dir / f"{document.path.stem}.json",
            self.mineru_dir / f"{document.path.stem}_content_list.json",
            self.mineru_dir / f"{document.path.stem}_content_list_v2.json",
            self.mineru_dir / document.doc_id / f"{document.path.stem}_content_list.json",
            self.mineru_dir / document.doc_id / f"{document.path.stem}_content_list_v2.json",
            self.mineru_dir / document.path.stem / f"{document.path.stem}_content_list.json",
            self.mineru_dir / document.path.stem / f"{document.path.stem}_content_list_v2.json",
        ]
        for candidate in candidates:
            if candidate.exists():
                return candidate
        search_roots = [
            self.mineru_dir / document.doc_id,
            self.mineru_dir / document.path.stem,
            self.mineru_dir,
        ]
        for root in search_roots:
            if not root.exists():
                continue
            for pattern in ("content_list.json", "*_content_list.json", "*_content_list_v2.json"):
                matches = sorted(root.rglob(pattern))
                if matches:
                    return matches[0]
        return None

    @staticmethod
    def _extract_items(payload: object) -> list[object]:
        if isinstance(payload, list):
            return payload
        if isinstance(payload, dict):
            for key in ("content_list", "contents", "data", "items"):
                value = payload.get(key)
                if isinstance(value, list):
                    return value
        return []

    @staticmethod
    def _parse_page_number(item: dict[str, object]) -> int:
        if isinstance(item.get("page_idx"), int):
            return int(item["page_idx"]) + 1
        if isinstance(item.get("page_idx"), str) and str(item["page_idx"]).isdigit():
            return int(str(item["page_idx"])) + 1
        for key in ("page_no", "page_num", "page_number"):
            value = item.get(key)
            if isinstance(value, int) and value > 0:
                return value
            if isinstance(value, str) and value.isdigit():
                return int(value)
        return 1
