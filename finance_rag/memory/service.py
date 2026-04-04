from __future__ import annotations

import logging
import re

from .base import MemoryBackend, MemoryRecord


LOGGER = logging.getLogger(__name__)

ENTITY_ALIASES = {
    "standard chartered": "standard chartered",
    "sc": "standard chartered",
    "citi": "citi",
    "citigroup": "citi",
}

METRIC_KEYWORDS = {
    "revenue": ("revenue", "revenues", "income", "operating income", "营收", "收入"),
    "net_profit": ("net profit", "profit", "net income", "净利润", "利润"),
    "cet1": ("cet1", "capital ratio", "资本充足率", "核心一级资本"),
    "rote": ("rote", "return on tangible equity"),
    "roe": ("roe", "return on equity"),
    "roa": ("roa", "return on assets"),
    "total_assets": ("total assets", "average assets", "总资产"),
    "loans": ("gross loans", "loans and advances", "customer loans", "贷款总额", "贷款"),
    "deposits": ("customer deposits", "deposit balances", "客户存款", "存款"),
    "capital": ("capital", "capital resources", "资本"),
    "asset_quality": ("asset quality", "贷款质量", "不良贷款", "npl"),
    "shareholder_return": ("shareholder return", "dividend", "分红", "股东回报"),
}


class UserPreferenceMemory:
    """Capture and reuse lightweight structured preferences from user prompts."""

    def __init__(self, backend: MemoryBackend) -> None:
        self.backend = backend

    def get_memory(self, user_id: str) -> MemoryRecord:
        return self.backend.get_memory(user_id)

    def update_memory(self, user_id: str, new_preferences: dict[str, str]) -> MemoryRecord:
        if not new_preferences:
            return self.get_memory(user_id)
        LOGGER.info("Updating long-term memory user_id=%s keys=%s", user_id, sorted(new_preferences.keys()))
        return self.backend.update_memory(user_id, new_preferences)

    def get_react_memory(self, user_id: str) -> object | None:
        return self.backend.get_react_memory(user_id)

    def get(self, user_id: str) -> MemoryRecord:
        return self.get_memory(user_id)

    def capture_from_message(self, user_id: str, message: str) -> MemoryRecord:
        updates = self.extract_updates(message)
        if not updates:
            return self.get_memory(user_id)
        return self.update_memory(user_id, updates)

    @staticmethod
    def extract_updates(message: str) -> dict[str, str]:
        lowered = re.sub(r"\s+", " ", message.lower()).strip()
        updates: dict[str, str] = {}

        if re.search(r"[\u4e00-\u9fff]", message):
            updates["language"] = "zh"
        if any(keyword in lowered for keyword in ("english", "英文", "reply in english", "answer in english")):
            updates["language"] = "en"
        if any(keyword in lowered for keyword in ("中文", "chinese", "用中文", "回答中文")):
            updates["language"] = "zh"

        if any(keyword in lowered for keyword in ("markdown table", "markdown表格", "表格", "table format")):
            updates["output_format"] = "markdown_table"
        elif any(keyword in lowered for keyword in ("bullet", "bullet points", "分点", "列表")):
            updates["output_format"] = "bullet_points"
        elif "markdown" in lowered:
            updates["output_format"] = "markdown"

        if any(keyword in lowered for keyword in ("先给结论", "结论先行", "conclusion first")):
            updates["answer_style"] = "conclusion_first"
        elif any(keyword in lowered for keyword in ("简洁", "concise", "brief", "短一点")):
            updates["answer_style"] = "concise"
        elif any(keyword in lowered for keyword in ("详细", "detailed", "展开", "detail")):
            updates["answer_style"] = "detailed"

        years = re.findall(r"\b20\d{2}\b", lowered)
        if years:
            updates["preferred_year"] = years[-1]

        entities = {
            canonical
            for alias, canonical in ENTITY_ALIASES.items()
            if re.search(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", lowered)
        }
        if entities:
            updates["preferred_entities"] = ", ".join(sorted(entities))

        preferred_metrics = [
            metric
            for metric, keywords in METRIC_KEYWORDS.items()
            if any(keyword in lowered for keyword in keywords)
        ]
        if preferred_metrics:
            updates["preferred_metrics"] = ", ".join(preferred_metrics)

        if "underlying" in lowered:
            updates["caliber"] = "underlying"
        elif "adjusted" in lowered:
            updates["caliber"] = "adjusted"
        elif "reported" in lowered or "statutory" in lowered:
            updates["caliber"] = "reported"

        return updates
