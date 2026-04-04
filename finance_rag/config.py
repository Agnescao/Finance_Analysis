from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import os
import sys

from finance_rag.env import load_project_env


load_project_env()


@dataclass(slots=True)
class AppSettings:
    project_root: Path = field(default_factory=lambda: Path(__file__).resolve().parent.parent)
    data_dir: Path = field(init=False)
    reports_dir: Path = field(init=False)
    memory_file: Path = field(init=False)
    mem0_dir: Path = field(init=False)
    default_user_id: str = field(default_factory=lambda: os.getenv("FINANCE_RAG_USER_ID", "demo-user"))
    default_language: str = field(default_factory=lambda: os.getenv("FINANCE_RAG_LANGUAGE", "zh"))
    app_mode: str = field(default_factory=lambda: os.getenv("FINANCE_RAG_MODE", "mock"))
    retrieval_top_k: int = field(default_factory=lambda: int(os.getenv("FINANCE_RAG_TOP_K", "5")))
    chunk_size: int = field(default_factory=lambda: int(os.getenv("FINANCE_RAG_CHUNK_SIZE", "800")))
    chunk_overlap: int = field(default_factory=lambda: int(os.getenv("FINANCE_RAG_CHUNK_OVERLAP", "120")))
    mineru_dir: Path = field(init=False)
    enable_mineru: bool = field(
        default_factory=lambda: os.getenv("FINANCE_RAG_ENABLE_MINERU", "true").lower() == "true"
    )
    mineru_command: str = field(default_factory=lambda: os.getenv("FINANCE_RAG_MINERU_CMD", "mineru"))
    mineru_backend: str = field(default_factory=lambda: os.getenv("FINANCE_RAG_MINERU_BACKEND", "pipeline"))
    mineru_method: str = field(default_factory=lambda: os.getenv("FINANCE_RAG_MINERU_METHOD", "auto"))
    mineru_lang: str = field(default_factory=lambda: os.getenv("FINANCE_RAG_MINERU_LANG", "en"))
    mineru_timeout_sec: int = field(default_factory=lambda: int(os.getenv("FINANCE_RAG_MINERU_TIMEOUT_SEC", "120")))
    mineru_max_retries: int = field(default_factory=lambda: int(os.getenv("FINANCE_RAG_MINERU_MAX_RETRIES", "2")))
    mineru_retry_backoff_sec: float = field(
        default_factory=lambda: float(os.getenv("FINANCE_RAG_MINERU_RETRY_BACKOFF_SEC", "2.0"))
    )
    mineru_workers: int = field(default_factory=lambda: int(os.getenv("FINANCE_RAG_MINERU_WORKERS", "2")))
    mineru_force_reparse: bool = field(
        default_factory=lambda: os.getenv("FINANCE_RAG_MINERU_FORCE_REPARSE", "false").lower() == "true"
    )
    milvus_uri: str = field(
        default_factory=lambda: os.getenv("FINANCE_RAG_MILVUS_URI", "tcp://120.26.48.71:19530")
    )
    milvus_user: str = field(default_factory=lambda: os.getenv("FINANCE_RAG_MILVUS_USER", "root"))
    milvus_password: str = field(default_factory=lambda: os.getenv("FINANCE_RAG_MILVUS_PASSWORD", "Milvus"))
    milvus_token: str = field(default_factory=lambda: os.getenv("FINANCE_RAG_MILVUS_TOKEN", ""))
    milvus_db_name: str = field(default_factory=lambda: os.getenv("FINANCE_RAG_MILVUS_DB", "default"))
    milvus_collection: str = field(default_factory=lambda: os.getenv("FINANCE_RAG_MILVUS_COLLECTION", "finance_reports_v1"))
    enable_milvus: bool = field(
        default_factory=lambda: os.getenv("FINANCE_RAG_ENABLE_MILVUS", "true").lower() == "true"
    )
    embedding_model: str = field(default_factory=lambda: os.getenv("FINANCE_RAG_EMBED_MODEL", "text-embedding-3-small"))
    embedding_api_key: str = field(
        default_factory=lambda: os.getenv("FINANCE_RAG_EMBED_API_KEY", os.getenv("OPENAI_API_KEY", ""))
    )
    embedding_base_url: str = field(default_factory=lambda: os.getenv("FINANCE_RAG_EMBED_BASE_URL", ""))
    embedding_dims: int = field(default_factory=lambda: int(os.getenv("FINANCE_RAG_EMBED_DIM", "1536")))
    dense_weight: float = field(default_factory=lambda: float(os.getenv("FINANCE_RAG_DENSE_WEIGHT", "0.7")))
    sparse_weight: float = field(default_factory=lambda: float(os.getenv("FINANCE_RAG_SPARSE_WEIGHT", "0.3")))
    enable_mem0: bool = field(
        default_factory=lambda: os.getenv("FINANCE_RAG_ENABLE_MEM0", "true").lower() == "true"
    )
    llm_model: str = field(default_factory=lambda: os.getenv("FINANCE_RAG_LLM_MODEL", "gpt-4.1-mini"))
    llm_api_key: str = field(
        default_factory=lambda: os.getenv("FINANCE_RAG_LLM_API_KEY", os.getenv("OPENAI_API_KEY", ""))
    )
    llm_base_url: str = field(default_factory=lambda: os.getenv("FINANCE_RAG_LLM_BASE_URL", ""))
    backend_host: str = field(default_factory=lambda: os.getenv("FINANCE_RAG_BACKEND_HOST", "127.0.0.1"))
    backend_port: int = field(default_factory=lambda: int(os.getenv("FINANCE_RAG_BACKEND_PORT", "8000")))
    backend_url: str = field(default_factory=lambda: os.getenv("FINANCE_RAG_BACKEND_URL", "http://127.0.0.1:8000"))
    enable_hitl: bool = field(
        default_factory=lambda: os.getenv("FINANCE_RAG_ENABLE_HITL", "true").lower() == "true"
    )
    max_clarification_rounds: int = field(
        default_factory=lambda: int(os.getenv("FINANCE_RAG_MAX_CLARIFICATION_ROUNDS", "2"))
    )
    min_retrieval_score: float = field(
        default_factory=lambda: float(os.getenv("FINANCE_RAG_MIN_RETRIEVAL_SCORE", "0.3"))
    )

    def __post_init__(self) -> None:
        self.data_dir = self.project_root / "data"
        self.reports_dir = self.data_dir / "reports"
        self.memory_file = self.data_dir / "user_memory.json"
        self.mem0_dir = self.data_dir / "mem0"
        self.mineru_dir = self.data_dir / "mineru"
        self.mineru_dir.mkdir(parents=True, exist_ok=True)
        if self.mineru_command == "mineru":
            mineru_exe = Path(sys.executable).with_name("mineru.exe")
            if mineru_exe.exists():
                self.mineru_command = str(mineru_exe)
