from __future__ import annotations

from dataclasses import dataclass
import re

from finance_rag.memory import MemoryRecord
from finance_rag.rag import RetrievalResult


@dataclass(slots=True)
class ClarificationResult:
    needs_clarification: bool
    question: str = ""
    trigger_code: str = ""
    partial_evidence: str = ""


class ClarificationPolicy:
    def __init__(self, *, min_retrieval_score: float = 0.3) -> None:
        self.min_retrieval_score = min_retrieval_score

    def is_clarification_reply(self, trigger_code: str, reply: str) -> bool:
        lowered = reply.lower().strip()
        if not lowered:
            return False

        if trigger_code == "P1":
            return self._has_entity_reply(lowered)
        if trigger_code in {"P2", "P6"}:
            return self._has_year_reply(lowered)
        if trigger_code in {"P3", "P5"}:
            return self._has_metric_reply(lowered)
        if trigger_code == "P4":
            return self._has_caliber_reply(lowered)
        if trigger_code == "R3":
            return self._has_partial_data_reply(lowered) or self._has_entity_reply(lowered)
        if trigger_code == "R4":
            return self._has_growth_fallback_reply(lowered)
        return False

    def check_pre_retrieval(
        self,
        query: str,
        memory: MemoryRecord,
        clarified: set[str],
    ) -> ClarificationResult:
        lowered = query.lower()
        preferences = memory.preferences
        direct_answer = any(token in lowered for token in ("直接回答", "不用问了", "skip clarification"))
        if direct_answer:
            return ClarificationResult(needs_clarification=False)

        has_entities_in_query = any(token in lowered for token in ("standard chartered", "citi", "citigroup", " sc "))
        has_entities_in_memory = bool(preferences.get("preferred_entities"))
        if "entities" not in clarified and not has_entities_in_query and not has_entities_in_memory:
            return ClarificationResult(
                needs_clarification=True,
                question="请问你想查哪家银行？Standard Chartered、Citi，还是两家对比？",
                trigger_code="P1",
            )

        has_year_in_query = bool(re.search(r"\b20\d{2}\b", query))
        has_year_in_memory = bool(preferences.get("preferred_year"))
        if "year" not in clarified and not has_year_in_query and not has_year_in_memory:
            return ClarificationResult(
                needs_clarification=True,
                question="请问你想查哪一年？2024 还是 2025？",
                trigger_code="P2",
            )

        broad_terms = ("financial situation", "overall performance", "财务状况", "整体表现")
        has_specific_metric = any(
            token in lowered
            for token in ("revenue", "profit", "income", "cet1", "rote", "营收", "收入", "净利润", "利润")
        )
        if "metrics" not in clarified and any(token in lowered for token in broad_terms) and not has_specific_metric:
            return ClarificationResult(
                needs_clarification=True,
                question="请明确比较维度：盈利能力、收入增长、资本充足、资产质量，还是股东回报？",
                trigger_code="P3",
            )

        has_profit = any(token in lowered for token in ("profit", "net income", "净利润", "利润"))
        has_caliber_in_query = any(token in lowered for token in ("reported", "underlying", "adjusted", "statutory"))
        has_caliber_in_memory = bool(preferences.get("caliber"))
        if "caliber" not in clarified and has_profit and not has_caliber_in_query and not has_caliber_in_memory:
            return ClarificationResult(
                needs_clarification=True,
                question="请确认利润口径：reported profit 还是 underlying/adjusted profit？",
                trigger_code="P4",
            )

        vague_metric_terms = ("performance", "表现", "情况", "指标")
        if "metrics" not in clarified and any(token in lowered for token in vague_metric_terms) and not has_specific_metric:
            return ClarificationResult(
                needs_clarification=True,
                question="请明确你关注的指标，例如 revenue、net profit、CET1、ROTE。",
                trigger_code="P5",
            )

        years = re.findall(r"\b20\d{2}\b", query)
        if years and not any(year in {"2024", "2025"} for year in years):
            return ClarificationResult(
                needs_clarification=True,
                question="当前知识库仅包含 2024 和 2025 年报。是否改为查询这两年？",
                trigger_code="P6",
            )

        return ClarificationResult(needs_clarification=False)

    def check_post_retrieval(
        self,
        query: str,
        retrieval: RetrievalResult,
        memory: MemoryRecord,
    ) -> ClarificationResult:
        chunks = retrieval.chunks
        if not chunks:
            return ClarificationResult(
                needs_clarification=True,
                question="未找到相关数据。请确认银行名称和年份是否正确，或尝试更具体的问题。",
                trigger_code="R1",
            )

        if retrieval.strategy != "local-metadata-fallback":
            max_score = max((chunk.score for chunk in chunks), default=0.0)
            if max_score < self.min_retrieval_score:
                return ClarificationResult(
                    needs_clarification=True,
                    question="找到的内容相关度较低。请尝试更具体的问题，例如指定具体指标或年份。",
                    trigger_code="R2",
                )

        lowered = query.lower()
        expected_banks = self._extract_expected_banks(lowered, memory)
        found_banks = {chunk.bank for chunk in chunks if chunk.bank != "Unknown"}
        if len(expected_banks) >= 2 and found_banks and len(found_banks) < len(expected_banks):
            missing_banks = sorted(expected_banks - found_banks)
            partial = self._build_partial_evidence(chunks)
            return ClarificationResult(
                needs_clarification=True,
                question=(
                    f"仅找到 {', '.join(sorted(found_banks))} 的数据，未找到 {', '.join(missing_banks)} 的相关内容。"
                    "是否仅展示已有数据？"
                ),
                trigger_code="R3",
                partial_evidence=partial,
            )

        is_growth_query = any(token in lowered for token in ("growth", "同比", "增速", "增长"))
        years_found = {chunk.year for chunk in chunks if chunk.year.isdigit()}
        has_growth_evidence = self._has_disclosed_growth_evidence(chunks)
        if is_growth_query and len(years_found) < 2 and not has_growth_evidence:
            return ClarificationResult(
                needs_clarification=True,
                question="当前仅找到单一年份的数据，缺少增长率对比基准。是否改为只展示绝对值？",
                trigger_code="R4",
            )

        return ClarificationResult(needs_clarification=False)

    @staticmethod
    def trigger_to_dimension(trigger_code: str) -> str:
        return {
            "P1": "entities",
            "P2": "year",
            "P3": "metrics",
            "P4": "caliber",
            "P5": "metrics",
            "P6": "year",
            "R3": "entities",
            "R4": "year",
        }.get(trigger_code, "")

    @staticmethod
    def _extract_expected_banks(lowered_query: str, memory: MemoryRecord) -> set[str]:
        banks: set[str] = set()
        if "standard chartered" in lowered_query or re.search(r"(?<![a-z])sc(?![a-z])", lowered_query):
            banks.add("Standard Chartered")
        if "citi" in lowered_query or "citigroup" in lowered_query:
            banks.add("Citi")
        if not banks:
            preferred_entities = str(memory.preferences.get("preferred_entities", ""))
            if "standard chartered" in preferred_entities:
                banks.add("Standard Chartered")
            if "citi" in preferred_entities:
                banks.add("Citi")
        return banks

    @staticmethod
    def _build_partial_evidence(chunks: list[object]) -> str:
        lines: list[str] = []
        for chunk in chunks[:3]:
            page_label = getattr(chunk, "page_label", "n/a")
            excerpt = getattr(chunk, "excerpt", "")
            bank = getattr(chunk, "bank", "Unknown")
            year = getattr(chunk, "year", "unknown")
            lines.append(f"- {bank} {year} {page_label}: {excerpt}")
        return "\n".join(lines)

    @staticmethod
    def _has_disclosed_growth_evidence(chunks: list[object]) -> bool:
        growth_pattern = re.compile(
            r"(\bvs\.?\s*20\d{2}\b|\bcompared to\b|\byear[- ]over[- ]year\b|\byoy\b|同比|增长|增速)",
            flags=re.IGNORECASE,
        )
        number_pattern = re.compile(
            r"(\$ ?\d[\d.,]*|\d[\d.,]* ?%|\d[\d.,]* ?bps|\d[\d.,]* basis points|\d[\d.,]* (?:billion|million|bn|m))",
            flags=re.IGNORECASE,
        )
        directional_tokens = ("growth of", "increased", "decreased", "up ", "down ", "higher", "lower")

        for chunk in chunks:
            excerpt = str(getattr(chunk, "excerpt", "") or "")
            if not excerpt:
                continue
            lowered_excerpt = excerpt.lower()
            if growth_pattern.search(excerpt) and number_pattern.search(excerpt):
                return True
            if any(token in lowered_excerpt for token in directional_tokens) and number_pattern.search(excerpt):
                return True
        return False

    @staticmethod
    def _has_entity_reply(lowered: str) -> bool:
        entity_tokens = (
            "standard chartered",
            "citi",
            "citigroup",
            "both",
            "compare both",
            "两家",
            "对比",
            "都看",
            "一起看",
        )
        return any(token in lowered for token in entity_tokens) or bool(
            re.search(r"(?<![a-z])sc(?![a-z])", lowered)
        )

    @staticmethod
    def _has_year_reply(lowered: str) -> bool:
        return bool(re.search(r"\b20\d{2}\b", lowered)) or any(
            token in lowered for token in ("latest", "this year", "今年", "最新")
        )

    @staticmethod
    def _has_metric_reply(lowered: str) -> bool:
        metric_tokens = (
            "profitability",
            "revenue growth",
            "capital adequacy",
            "asset quality",
            "shareholder return",
            "revenue",
            "profit",
            "income",
            "net income",
            "net profit",
            "cet1",
            "rote",
            "roe",
            "roa",
            "capital",
            "asset",
            "loan",
            "deposit",
            "盈利能力",
            "收入增长",
            "资本充足",
            "资产质量",
            "股东回报",
            "营收",
            "收入",
            "利润",
            "净利润",
            "资本",
            "资产",
            "贷款",
            "存款",
        )
        return any(token in lowered for token in metric_tokens)

    @staticmethod
    def _has_caliber_reply(lowered: str) -> bool:
        return any(token in lowered for token in ("reported", "underlying", "adjusted", "statutory"))

    @staticmethod
    def _has_partial_data_reply(lowered: str) -> bool:
        return any(
            token in lowered
            for token in (
                "show partial",
                "partial",
                "continue",
                "use what you have",
                "先看已有",
                "只看已有",
                "继续",
                "可以",
                "好的",
            )
        )

    @staticmethod
    def _has_growth_fallback_reply(lowered: str) -> bool:
        return any(
            token in lowered
            for token in (
                "absolute",
                "show absolute",
                "continue",
                "yes",
                "只看绝对值",
                "继续",
                "可以",
                "好的",
            )
        )
