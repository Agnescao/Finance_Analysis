from __future__ import annotations

import logging

from finance_rag.agent import FinanceChatAgent
from finance_rag.agent.clarification import ClarificationPolicy
from finance_rag.config import AppSettings
from finance_rag.memory import LocalJsonMemory, Mem0MemoryAdapter, UserPreferenceMemory
from finance_rag.rag import (
    MilvusHybridRetriever,
    MilvusSettings,
    OpenAIEmbeddingClient,
    ReportCatalog,
    ReportRetriever,
)


LOGGER = logging.getLogger(__name__)


def build_agent(settings: AppSettings | None = None) -> FinanceChatAgent:
    settings = settings or AppSettings()
    LOGGER.info(
        "Building agent llm_model=%s enable_mem0=%s enable_milvus=%s enable_hitl=%s max_clarification_rounds=%s top_k=%s",
        settings.llm_model,
        settings.enable_mem0,
        settings.enable_milvus,
        settings.enable_hitl,
        settings.max_clarification_rounds,
        settings.retrieval_top_k,
    )

    memory_backend = LocalJsonMemory(settings.memory_file)
    if settings.enable_mem0:
        try:
            memory_backend = Mem0MemoryAdapter(settings.memory_file, settings.mem0_dir)
            LOGGER.info("Using Mem0MemoryAdapter for long-term memory")
        except Exception:
            LOGGER.exception("Failed to initialize Mem0MemoryAdapter; falling back to LocalJsonMemory")
            memory_backend = LocalJsonMemory(settings.memory_file)

    memory_service = UserPreferenceMemory(memory_backend)

    report_catalog = ReportCatalog(settings.reports_dir)
    retriever = ReportRetriever(report_catalog)
    if settings.enable_milvus:
        try:
            embedding_client = OpenAIEmbeddingClient(
                model=settings.embedding_model,
                api_key=settings.embedding_api_key or None,
                base_url=settings.embedding_base_url or None,
                dimension_override=settings.embedding_dims,
            )
            retriever = MilvusHybridRetriever(
                MilvusSettings(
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
                ),
                embedding_client=embedding_client,
            )
            LOGGER.info("Using MilvusHybridRetriever top_k=%s", settings.retrieval_top_k)
        except Exception:
            LOGGER.exception("Failed to initialize MilvusHybridRetriever; falling back to ReportRetriever")
            retriever = ReportRetriever(report_catalog)

    return FinanceChatAgent(
        memory=memory_service,
        retriever=retriever,
        clarification_policy=ClarificationPolicy(min_retrieval_score=settings.min_retrieval_score),
        llm_model=settings.llm_model,
        llm_api_key=settings.llm_api_key,
        llm_base_url=settings.llm_base_url,
        enable_hitl=settings.enable_hitl,
        max_clarification_rounds=settings.max_clarification_rounds,
    )
