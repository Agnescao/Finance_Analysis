from __future__ import annotations

from pathlib import Path
import json

from .base import MemoryBackend, MemoryRecord


class LocalJsonMemory(MemoryBackend):
    def __init__(self, storage_path: Path) -> None:
        self.storage_path = storage_path
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.storage_path.exists():
            self.storage_path.write_text("{}", encoding="utf-8")

    def get_preferences(self, user_id: str) -> MemoryRecord:
        payload = self._read()
        preferences = payload.get(user_id, {})
        return MemoryRecord(user_id=user_id, preferences=preferences)

    def update_preferences(self, user_id: str, updates: dict[str, object]) -> MemoryRecord:
        payload = self._read()
        current = payload.get(user_id, {})
        current.update(updates)
        payload[user_id] = current
        self.storage_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return MemoryRecord(user_id=user_id, preferences=current)

    def _read(self) -> dict[str, dict[str, object]]:
        raw_text = self.storage_path.read_text(encoding="utf-8").strip()
        if not raw_text:
            return {}
        return json.loads(raw_text)
