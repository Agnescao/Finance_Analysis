from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class ReportDocument:
    doc_id: str
    bank: str
    year: str
    report_type: str
    source_type: str
    source_priority: int
    path: Path


class ReportCatalog:
    def __init__(self, reports_dir: Path) -> None:
        self.reports_dir = reports_dir

    def discover(self) -> list[ReportDocument]:
        if not self.reports_dir.exists():
            return []

        documents: list[ReportDocument] = []
        for path in sorted(self.reports_dir.iterdir()):
            if not path.is_file():
                continue
            name = path.name.lower()
            bank = self._infer_bank(name)
            year = self._infer_year(name)
            source_type = path.suffix.lstrip(".") or "unknown"
            documents.append(
                ReportDocument(
                    doc_id=self._infer_doc_id(name),
                    bank=bank,
                    year=year,
                    report_type=self._infer_report_type(name),
                    source_type=source_type,
                    source_priority=self._infer_source_priority(source_type),
                    path=path,
                )
            )
        return documents

    @staticmethod
    def _infer_doc_id(file_name: str) -> str:
        if "standard-chartered" in file_name and "2025" in file_name:
            return "sc_2025_ar"
        if "standard-chartered" in file_name and "2024" in file_name:
            return "sc_2024_ar"
        if "citi" in file_name and "2025" in file_name and "10-k" in file_name:
            return "citi_2025_10k"
        if "citi" in file_name and "2024" in file_name:
            return "citi_2024_ar"
        stem = Path(file_name).stem
        return stem.replace(" ", "_").replace("-", "_")

    @staticmethod
    def _infer_bank(file_name: str) -> str:
        if "standard-chartered" in file_name:
            return "Standard Chartered"
        if "citi" in file_name or "citigroup" in file_name:
            return "Citi"
        return "Unknown"

    @staticmethod
    def _infer_year(file_name: str) -> str:
        for year in ("2025", "2024", "2023"):
            if year in file_name:
                return year
        return "unknown"

    @staticmethod
    def _infer_report_type(file_name: str) -> str:
        if "10-k" in file_name or "10k" in file_name:
            return "10k"
        return "annual_report"

    @staticmethod
    def _infer_source_priority(source_type: str) -> int:
        if source_type == "pdf":
            return 100
        if source_type == "html":
            return 50
        return 10
