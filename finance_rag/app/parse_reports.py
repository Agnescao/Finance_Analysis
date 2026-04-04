from __future__ import annotations

import argparse
import logging
from pathlib import Path

from finance_rag.config import AppSettings
from finance_rag.rag import MinerUPdfParser, ReportCatalog, ReportDocument


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Parse report PDFs with MinerU.")
    parser.add_argument(
        "--file",
        dest="target_file",
        help="Parse only one PDF. Accepts a filename under data/reports, a relative path, or an absolute path.",
    )
    return parser.parse_args()


def select_pdf_documents(
    catalog: ReportCatalog,
    reports_dir: Path,
    *,
    target_file: str | None,
) -> list[ReportDocument]:
    pdf_documents = [document for document in catalog.discover() if document.source_type == "pdf"]
    if not target_file:
        return pdf_documents

    requested = Path(target_file)
    requested_name = requested.name.lower()
    requested_stem = requested.stem.lower()
    requested_path = requested.resolve(strict=False)

    matches: list[ReportDocument] = []
    for document in pdf_documents:
        document_path = document.path.resolve(strict=False)
        if document_path == requested_path:
            matches.append(document)
            continue
        try:
            relative_path = document_path.relative_to(reports_dir.resolve(strict=False))
        except ValueError:
            relative_path = document.path
        relative_path_str = str(relative_path).replace("\\", "/").lower()
        if document.path.name.lower() == requested_name:
            matches.append(document)
            continue
        if document.path.stem.lower() == requested_stem:
            matches.append(document)
            continue
        if str(requested).replace("\\", "/").lower() == relative_path_str:
            matches.append(document)

    unique_matches: list[ReportDocument] = []
    seen_doc_ids: set[str] = set()
    for document in matches:
        if document.doc_id in seen_doc_ids:
            continue
        seen_doc_ids.add(document.doc_id)
        unique_matches.append(document)
    return unique_matches


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
    )
    args = parse_args()
    settings = AppSettings()
    parser = MinerUPdfParser(
        output_dir=settings.mineru_dir,
        command=settings.mineru_command,
        backend=settings.mineru_backend,
        method=settings.mineru_method,
        lang=settings.mineru_lang,
        timeout_sec=settings.mineru_timeout_sec,
        max_retries=settings.mineru_max_retries,
        retry_backoff_sec=settings.mineru_retry_backoff_sec,
        force_reparse=settings.mineru_force_reparse,
    )
    catalog = ReportCatalog(settings.reports_dir)
    pdf_documents = select_pdf_documents(catalog, settings.reports_dir, target_file=args.target_file)
    if args.target_file:
        logging.info("Single-file mode enabled. target=%s matched=%d", args.target_file, len(pdf_documents))
    if args.target_file and not pdf_documents:
        raise SystemExit(f"No PDF matched --file {args.target_file!r} under {settings.reports_dir}.")
    logging.info(
        "Discovered %d PDF files in %s. workers=%d output_dir=%s",
        len(pdf_documents),
        settings.reports_dir,
        max(1, settings.mineru_workers),
        settings.mineru_dir,
    )
    parsed_outputs = parser.parse_documents(pdf_documents, max_workers=max(1, settings.mineru_workers))

    parsed_count = 0
    for document in pdf_documents:
        output = parsed_outputs.get(document.doc_id)
        if output is None:
            continue
        print(f"Parsed {document.path.name} -> {output}")
        parsed_count += 1

    logging.info("Parse command finished. ready=%d total=%d", parsed_count, len(pdf_documents))
    print(f"Parsed {parsed_count} PDF files into {settings.mineru_dir}.")


if __name__ == "__main__":
    main()
