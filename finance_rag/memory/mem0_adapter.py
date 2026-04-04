from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any

from .base import MemoryBackend, MemoryRecord
from .local_json import LocalJsonMemory


LOGGER = logging.getLogger(__name__)
DEFAULT_MEM0_AGENT_ID = "finance-rag"


class Mem0MemoryAdapter(MemoryBackend):
    """Hybrid adapter: local structured preferences + official LlamaIndex Mem0 memory."""

    def __init__(self, storage_path: Path, mem0_dir: Path) -> None:
        self.local_backend = LocalJsonMemory(storage_path)
        self.mem0_dir = mem0_dir
        self.mem0_dir.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("MEM0_DIR", str(self.mem0_dir))
        self._react_memories: dict[str, object] = {}
        self._memory_factory: object | None = None
        self._memory_client: object | None = None
        self._search_msg_limit = 4

        try:
            from llama_index.memory.mem0 import Mem0Memory
        except ImportError as exc:
            raise RuntimeError(
                "llama_index.memory.mem0.Mem0Memory is not installed."
            ) from exc

        self._memory_factory = Mem0Memory
        self._memory_client = self._build_mem0_client()
        LOGGER.info("Mem0MemoryAdapter initialized official integration search_msg_limit=%s", self._search_msg_limit)

    def get_memory(self, user_id: str) -> MemoryRecord:
        local_record = self.local_backend.get_memory(user_id)
        semantic_memories = self._load_semantic_memories(user_id)
        LOGGER.info(
            "Loaded memory user_id=%s preference_keys=%s semantic_memory_count=%s",
            user_id,
            sorted(local_record.preferences.keys()),
            len(semantic_memories),
        )
        return MemoryRecord(
            user_id=user_id,
            preferences=local_record.preferences,
            semantic_memories=semantic_memories,
        )

    def update_memory(self, user_id: str, updates: dict[str, object]) -> MemoryRecord:
        local_record = self.local_backend.update_memory(user_id, updates)
        if updates:
            message = "User preference updates: " + ", ".join(f"{key}={value}" for key, value in updates.items())
            LOGGER.info("Syncing preference update to mem0 user_id=%s message=%s", user_id, message)
            try:
                memory = self._get_or_create_react_memory(user_id)
                if memory is not None and hasattr(memory, "_client") and memory._client is not None:
                    memory.add(message)
                    LOGGER.info("Synced memory update to mem0 user_id=%s keys=%s", user_id, sorted(updates.keys()))
                else:
                    LOGGER.debug("Skipping mem0 sync: no mem0 client available user_id=%s", user_id)
            except Exception:
                LOGGER.exception("Failed to sync preference update to mem0 user_id=%s", user_id)
        return MemoryRecord(
            user_id=user_id,
            preferences=local_record.preferences,
            semantic_memories=self._load_semantic_memories(user_id),
        )

    def get_react_memory(self, user_id: str) -> object | None:
        return self._get_or_create_react_memory(user_id)

    def _load_semantic_memories(self, user_id: str) -> list[str]:
        memory = self._get_or_create_react_memory(user_id)
        if memory is None:
            LOGGER.debug("No mem0 memory instance available for semantic search user_id=%s", user_id)
            return []
        if not (hasattr(memory, "_client") and memory._client is not None):
            LOGGER.debug("Mem0 memory has no active client; skipping semantic search user_id=%s", user_id)
            return []
        search_query = "user preferences for answer style, output format, financial metrics, datasets, and entities"
        try:
            LOGGER.info("Searching mem0 semantic memory user_id=%s query=%s", user_id, search_query[:80])
            filters = self._build_mem0_filters(user_id)
            payload = memory.search(search_query, filters=filters)
            results = payload.get("results", []) if isinstance(payload, dict) else []
            semantic_memories = [
                str(item.get("memory", "")).strip()
                for item in results
                if isinstance(item, dict) and item.get("memory")
            ]
            LOGGER.info(
                "Mem0 semantic search completed user_id=%s result_count=%s previews=%s",
                user_id,
                len(semantic_memories),
                [m[:60] for m in semantic_memories[:3]],
            )
            return semantic_memories
        except Exception:
            LOGGER.exception("Failed to search mem0 semantic memory user_id=%s", user_id)
            return []

    def _build_mem0_client(self) -> object | None:
        api_key = os.getenv("MEM0_API_KEY", "").strip()
        host = os.getenv("MEM0_HOST", "").strip() or None
        org_id = os.getenv("MEM0_ORG_ID", "").strip() or None
        project_id = os.getenv("MEM0_PROJECT_ID", "").strip() or None
        if not api_key:
            LOGGER.info("MEM0_API_KEY not configured; official Mem0Memory will run without remote client initialization")
            return None
        try:
            from mem0 import MemoryClient

            client = MemoryClient(api_key=api_key, host=host, org_id=org_id, project_id=project_id)
            LOGGER.info("Created Mem0 MemoryClient host=%s project_id=%s", host or "default", project_id or "default")
            return client
        except Exception:
            LOGGER.exception("Failed to create Mem0 MemoryClient; adapter will fall back to local structured memory only")
            return None

    def _get_or_create_react_memory(self, user_id: str) -> object | None:
        cached = self._react_memories.get(user_id)
        if cached is not None:
            LOGGER.debug("Returning cached Mem0Memory for user_id=%s", user_id)
            return cached
        if self._memory_factory is None:
            LOGGER.debug("No Mem0Memory factory available; returning None for user_id=%s", user_id)
            return None
        if self._memory_client is None:
            LOGGER.debug("No Mem0 client (MEM0_API_KEY not set); returning None for user_id=%s", user_id)
            self._react_memories[user_id] = None
            return None
        context = self._build_mem0_context(user_id)
        try:
            memory = self._memory_factory.from_client(
                context=context,
                api_key=os.getenv("MEM0_API_KEY", "").strip() or None,
                host=os.getenv("MEM0_HOST", "").strip() or None,
                org_id=os.getenv("MEM0_ORG_ID", "").strip() or None,
                project_id=os.getenv("MEM0_PROJECT_ID", "").strip() or None,
                search_msg_limit=self._search_msg_limit,
            )
            LOGGER.info(
                "Created Mem0Memory from_client user_id=%s search_msg_limit=%s",
                user_id,
                self._search_msg_limit,
            )
        except Exception:
            LOGGER.exception("Failed to build Mem0Memory for user_id=%s", user_id)
            memory = None
        self._react_memories[user_id] = memory
        return memory

    @staticmethod
    def _build_mem0_context(user_id: str) -> dict[str, object]:
        # LlamaIndex's Mem0Context.build_filter() combines user_id and agent_id with OR.
        # To avoid cross-user leakage while still forcing the platform path that uses filters,
        # derive a unique agent scope per user instead of sharing one global agent_id.
        return {
            "user_id": user_id,
            "agent_id": Mem0MemoryAdapter._build_user_scoped_agent_id(user_id),
        }

    @staticmethod
    def _build_mem0_filters(user_id: str) -> dict[str, object]:
        return {
            "AND": [
                {"user_id": user_id},
                {"agent_id": Mem0MemoryAdapter._build_user_scoped_agent_id(user_id)},
            ]
        }

    @staticmethod
    def _build_user_scoped_agent_id(user_id: str) -> str:
        compact = re.sub(r"[^a-zA-Z0-9._-]+", "-", user_id).strip("-")
        if not compact:
            compact = "anonymous"
        base_agent = os.getenv("FINANCE_RAG_MEM0_AGENT_ID", DEFAULT_MEM0_AGENT_ID).strip() or DEFAULT_MEM0_AGENT_ID
        return f"{base_agent}:{compact[:64]}"
