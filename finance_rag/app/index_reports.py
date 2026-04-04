from __future__ import annotations

import argparse
import logging
from pathlib import Path
from typing import Protocol

from finance_rag.config import AppSettings
from finance_rag.rag import (
    FinancialChunkBuilder,
    MilvusCollectionManager,
    MilvusSettings,
    MinerUContentLoader,
    MinerUPdfParser,
    MinerUMilvusIndexer,
    OpenAIEmbeddingClient,
    ReportCatalog,
    ReportDocument,
)


class ReportCatalogProtocol(Protocol):
    def discover(self) -> list[ReportDocument]:
        ...


class StaticReportCatalog:
    def __init__(self, documents: list[ReportDocument]) -> None:
        self._documents = documents

    def discover(self) -> list[ReportDocument]:
        return list(self._documents)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build Milvus index from MinerU outputs.")
    parser.add_argument(
        "--file",
        dest="target_file",
        help="Index only one PDF. Accepts a filename under data/reports, a relative path, or an absolute path.",
    )
    parser.add_argument(
        "--skip-parse",
        action="store_true",
        help="Do not invoke MinerU parsing. Only use existing outputs under data/mineru.",
    )
    parser.add_argument(
        "--append",
        action="store_true",
        help="Append/upsert into the existing Milvus collection instead of dropping and recreating it.",
    )
    parser.add_argument(
        "--replace-docs",
        action="store_true",
        help="When used with --append, delete existing rows for the selected doc_id values before indexing.",
    )
    parser.add_argument(
        "--delete-docs-only",
        action="store_true",
        help="Delete existing rows for the selected doc_id values and exit without inserting new chunks.",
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
    milvus_settings = MilvusSettings(
        uri=settings.milvus_uri,
        user=settings.milvus_user,
        password=settings.milvus_password,
        token=settings.milvus_token,
        db_name=settings.milvus_db_name,
        collection_name=settings.milvus_collection,
        embedding_model=settings.embedding_model,
        dense_weight=settings.dense_weight,
        sparse_weight=settings.sparse_weight,
        top_k=settings.retrieval_top_k,
    )
    embedding_client = OpenAIEmbeddingClient(
        model=settings.embedding_model,
        api_key=settings.embedding_api_key or None,
        base_url=settings.embedding_base_url or None,
        dimension_override=settings.embedding_dims,
    )
    chunk_builder = FinancialChunkBuilder(
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
    )
    discovered_catalog = ReportCatalog(settings.reports_dir)
    selected_documents = select_pdf_documents(discovered_catalog, settings.reports_dir, target_file=args.target_file)
    if args.target_file:
        logging.info("Single-file index mode enabled. target=%s matched=%d", args.target_file, len(selected_documents))
    if args.target_file and not selected_documents:
        raise SystemExit(f"No PDF matched --file {args.target_file!r} under {settings.reports_dir}.")
    catalog: ReportCatalogProtocol = StaticReportCatalog(selected_documents)
    mineru_parser = None
    if settings.enable_mineru and not args.skip_parse:
        mineru_parser = MinerUPdfParser(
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
    logging.info(
        "Start index rebuild. reports_dir=%s mineru_dir=%s collection=%s workers=%d selected_docs=%d skip_parse=%s append=%s replace_docs=%s delete_docs_only=%s",
        settings.reports_dir,
        settings.mineru_dir,
        settings.milvus_collection,
        max(1, settings.mineru_workers),
        len(selected_documents),
        args.skip_parse,
        args.append,
        args.replace_docs,
        args.delete_docs_only,
    )
    mineru_loader = MinerUContentLoader(settings.mineru_dir, chunk_builder=chunk_builder, parser=mineru_parser)
    collection_manager = MilvusCollectionManager(milvus_settings, embedding_client=embedding_client)
    indexer = MinerUMilvusIndexer(
        report_catalog=catalog,
        mineru_loader=mineru_loader,
        embedding_client=embedding_client,
        collection_manager=collection_manager,
        parse_workers=settings.mineru_workers,
    )

    inserted = indexer.rebuild(
        recreate_collection=not args.append,
        replace_existing_docs=args.replace_docs,
        delete_only=args.delete_docs_only,
    )
    logging.info("Index rebuild finished. inserted_chunks=%d collection=%s", inserted, settings.milvus_collection)
    if args.delete_docs_only:
        print(f"Deleted selected docs from Milvus collection `{settings.milvus_collection}`.")
    else:
        print(f"Indexed {inserted} chunks into Milvus collection `{settings.milvus_collection}`.")


if __name__ == "__main__":
    main()
