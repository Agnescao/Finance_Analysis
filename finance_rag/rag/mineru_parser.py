from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
import logging
import os
import shutil
import subprocess
import time

from .catalog import ReportDocument


class MinerUNotAvailableError(RuntimeError):
    """Raised when MinerU is required but not installed or not found."""


logger = logging.getLogger(__name__)


@dataclass(slots=True)
class MinerUPdfParser:
    output_dir: Path
    command: str = "mineru"
    backend: str = "pipeline"
    method: str = "auto"
    lang: str = "en"
    force_reparse: bool = False

    def ensure_parsed(self, document: ReportDocument) -> Path | None:
        existing = self._resolve_existing_output(document)
        if existing is not None and not self.force_reparse:
            logger.info("Reuse existing MinerU output for %s -> %s", document.path.name, existing)
            return existing
        if document.source_type != "pdf":
            return existing

        executable = self._resolve_executable()
        self.output_dir.mkdir(parents=True, exist_ok=True)

        args = [executable, "-p", str(document.path), "-o", str(self.output_dir)]
        if self.backend:
            args.extend(["-b", self.backend])
        if self.method:
            args.extend(["-m", self.method])
        if self.lang:
            args.extend(["-l", self.lang])

        logger.info(
            "Start parsing %s with MinerU. backend=%s method=%s lang=%s force_reparse=%s",
            document.path.name,
            self.backend or "default",
            self.method or "default",
            self.lang or "default",
            self.force_reparse,
        )
        started_at = time.perf_counter()
        env = os.environ.copy()
        completed = subprocess.run(args, capture_output=True, text=True, env=env, check=False)
        elapsed = time.perf_counter() - started_at
        if completed.returncode != 0:
            stderr = (completed.stderr or completed.stdout or "").strip()
            logger.error(
                "MinerU failed for %s after %.1fs. Error: %s",
                document.path.name,
                elapsed,
                stderr or "<empty>",
            )
            raise RuntimeError(
                f"MinerU failed for {document.path.name}. Command: {' '.join(args)}. Error: {stderr}"
            )

        parsed = self._resolve_existing_output(document)
        if parsed is None:
            logger.error(
                "MinerU finished for %s in %.1fs but no content_list output was found in %s.",
                document.path.name,
                elapsed,
                self.output_dir,
            )
            raise RuntimeError(
                f"MinerU finished but no content_list output was found under {self.output_dir} for {document.path.name}."
            )
        logger.info("Finished parsing %s in %.1fs -> %s", document.path.name, elapsed, parsed)
        return parsed

    def parse_documents(self, documents: list[ReportDocument], *, max_workers: int = 1) -> dict[str, Path]:
        pdf_documents = [document for document in documents if document.source_type == "pdf"]
        if not pdf_documents:
            logger.info("No PDF files found for MinerU parsing.")
            return {}
        total = len(pdf_documents)
        logger.info(
            "Start MinerU batch parse: total=%d workers=%d output_dir=%s",
            total,
            max_workers,
            self.output_dir,
        )
        if max_workers <= 1:
            parsed: dict[str, Path] = {}
            for index, document in enumerate(pdf_documents, start=1):
                logger.info("Batch progress %d/%d: preparing %s", index, total, document.path.name)
                result = self.ensure_parsed(document)
                if result is not None:
                    parsed[document.doc_id] = result
                logger.info("Batch progress %d/%d completed: %s", index, total, document.path.name)
            logger.info("Finished MinerU batch parse: %d/%d PDF files ready.", len(parsed), total)
            return parsed

        parsed: dict[str, Path] = {}
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {executor.submit(self.ensure_parsed, document): document for document in pdf_documents}
            completed_count = 0
            for future in as_completed(futures):
                document = futures[future]
                try:
                    result = future.result()
                except Exception:
                    completed_count += 1
                    logger.exception(
                        "Batch progress %d/%d failed: %s",
                        completed_count,
                        total,
                        document.path.name,
                    )
                    raise
                completed_count += 1
                if result is not None:
                    parsed[document.doc_id] = result
                logger.info("Batch progress %d/%d completed: %s", completed_count, total, document.path.name)
        logger.info("Finished MinerU batch parse: %d/%d PDF files ready.", len(parsed), total)
        return parsed

    def _resolve_existing_output(self, document: ReportDocument) -> Path | None:
        exact_candidates = [
            self.output_dir / document.doc_id / "content_list.json",
            self.output_dir / document.path.stem / "content_list.json",
            self.output_dir / f"{document.path.stem}.json",
            self.output_dir / f"{document.path.stem}_content_list.json",
            self.output_dir / document.doc_id / f"{document.path.stem}_content_list.json",
            self.output_dir / document.path.stem / f"{document.path.stem}_content_list.json",
        ]
        for candidate in exact_candidates:
            if candidate.exists():
                return candidate

        search_roots = [
            self.output_dir / document.doc_id,
            self.output_dir / document.path.stem,
            self.output_dir,
        ]
        patterns = ["content_list.json", "*_content_list.json"]
        for root in search_roots:
            if not root.exists():
                continue
            for pattern in patterns:
                matches = sorted(root.rglob(pattern))
                if matches:
                    return matches[0]
        return None

    def _resolve_executable(self) -> str:
        direct_path = Path(self.command)
        if direct_path.exists():
            return str(direct_path)
        resolved = shutil.which(self.command)
        if resolved:
            return resolved
        raise MinerUNotAvailableError(
            "MinerU CLI was not found. Install `mineru[all]==3.0.7` in the active virtual environment "
            "or set FINANCE_RAG_MINERU_CMD to the full path of mineru.exe."
        )
