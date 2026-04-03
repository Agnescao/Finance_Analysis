from __future__ import annotations

import os
from pathlib import Path

from .local_json import LocalJsonMemory
from .base import MemoryBackend, MemoryRecord


class Mem0MemoryAdapter(MemoryBackend):
    """Hybrid adapter: local structured preferences + optional Mem0 semantic memory."""

    def __init__(self, storage_path: Path, mem0_dir: Path) -> None:
        self.local_backend = LocalJsonMemory(storage_path)
        self.mem0_dir = mem0_dir
        self.mem0_dir.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("MEM0_DIR", str(self.mem0_dir))
        llm_api_key = os.getenv("FINANCE_RAG_LLM_API_KEY") or os.getenv("OPENAI_API_KEY")
        embed_api_key = os.getenv("FINANCE_RAG_EMBED_API_KEY") or llm_api_key
        try:
            from mem0 import Memory
        except ImportError as exc:
            raise RuntimeError(
                "Mem0 is not installed. Install optional dependencies before using this adapter."
            ) from exc
        if not llm_api_key:
            raise RuntimeError("FINANCE_RAG_LLM_API_KEY or OPENAI_API_KEY is required to enable the Mem0 adapter.")
        if not embed_api_key:
            raise RuntimeError("FINANCE_RAG_EMBED_API_KEY or OPENAI_API_KEY is required to enable the Mem0 adapter.")

        self._memory = Memory.from_config(
            {
                "vector_store": {
                    "provider": "qdrant",
                    "config": {
                        "collection_name": "finance_rag_memory",
                        "path": str(self.mem0_dir / "qdrant"),
                        "embedding_model_dims": int(os.getenv("FINANCE_RAG_EMBED_DIM", "1024")),
                    },
                },
                "llm": {
                    "provider": "openai",
                    "config": {
                        "model": os.getenv("FINANCE_RAG_LLM_MODEL", os.getenv("MEM0_LLM_MODEL", "gpt-4.1-mini")),
                        "api_key": llm_api_key,
                        "openai_base_url": os.getenv("FINANCE_RAG_LLM_BASE_URL", ""),
                    },
                },
                "embedder": {
                    "provider": "openai",
                    "config": {
                        "model": os.getenv("FINANCE_RAG_EMBED_MODEL", os.getenv("MEM0_EMBED_MODEL", "text-embedding-v3")),
                        "api_key": embed_api_key,
                        "openai_base_url": os.getenv("FINANCE_RAG_EMBED_BASE_URL", ""),
                        "embedding_dims": int(os.getenv("FINANCE_RAG_EMBED_DIM", "1024")),
                    },
                },
            }
        )

    def get_preferences(self, user_id: str) -> MemoryRecord:
        local_record = self.local_backend.get_preferences(user_id)
        semantic_memories: list[str] = []
        try:
            payload = self._memory.search(
                "user preferences for answer style, output format, financial metrics, datasets, and entities",
                user_id=user_id,
                limit=5,
            )
            semantic_memories = [
                item["memory"] for item in payload.get("results", []) if item.get("memory")
            ]
        except Exception:
            semantic_memories = []
        return MemoryRecord(
            user_id=user_id,
            preferences=local_record.preferences,
            semantic_memories=semantic_memories,
        )

    def update_preferences(self, user_id: str, updates: dict[str, object]) -> MemoryRecord:
        local_record = self.local_backend.update_preferences(user_id, updates)
        message = "User preference updates: " + ", ".join(f"{key}={value}" for key, value in updates.items())
        try:
            self._memory.add(message, user_id=user_id)
        except Exception:
            pass
        return self.get_preferences(user_id)
