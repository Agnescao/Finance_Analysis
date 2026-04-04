from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class MemoryRecord:
    user_id: str
    preferences: dict[str, Any] = field(default_factory=dict)
    semantic_memories: list[str] = field(default_factory=list)


class MemoryBackend:
    def get_memory(self, user_id: str) -> MemoryRecord:
        raise NotImplementedError

    def update_memory(self, user_id: str, updates: dict[str, Any]) -> MemoryRecord:
        raise NotImplementedError

    def get_react_memory(self, user_id: str) -> object | None:
        return None

    def get_preferences(self, user_id: str) -> MemoryRecord:
        return self.get_memory(user_id)

    def update_preferences(self, user_id: str, updates: dict[str, Any]) -> MemoryRecord:
        return self.update_memory(user_id, updates)
