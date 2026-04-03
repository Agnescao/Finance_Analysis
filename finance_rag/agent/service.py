from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
import json
import logging
import os
import re
from typing import Any

from finance_rag.memory import MemoryRecord, UserPreferenceMemory
from finance_rag.rag import RetrievalResult

from .clarification import ClarificationPolicy, ClarificationResult


LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class AgentPlan:
    original_query: str
    retrieval_query: str
    language: str
    output_format: str
    answer_style: str
    caliber: str
    preferred_metrics: list[str] = field(default_factory=list)
    expected_entities: list[str] = field(default_factory=list)
    expected_years: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(slots=True)
class AgentResponse:
    message: str
    needs_user_input: bool = False
    sources: list[str] = field(default_factory=list)
    trigger_code: str = ""
    partial_evidence: str = ""
    plan: AgentPlan | None = None


@dataclass(slots=True)
class AgentSessionState:
    clarification_rounds: int = 0
    clarified_dimensions: set[str] = field(default_factory=set)
    pending_query: str = ""
    pending_trigger_code: str = ""


@dataclass(slots=True)
class AgentTurnContext:
    user_id: str
    session_id: str
    query: str
    memory_record: MemoryRecord
    plan: AgentPlan | None = None
    retrieval: RetrievalResult | None = None


class FinanceChatAgent:
    def __init__(
        self,
        memory: UserPreferenceMemory,
        retriever: object,
        *,
        clarification_policy: ClarificationPolicy | None = None,
        llm_model: str = "gpt-4.1-mini",
        llm_api_key: str = "",
        llm_base_url: str = "",
        enable_hitl: bool = True,
        max_clarification_rounds: int = 2,
    ) -> None:
        self.memory = memory
        self.retriever = retriever
        self.clarification_policy = clarification_policy or ClarificationPolicy()
        self.enable_hitl = enable_hitl
        self.max_clarification_rounds = max_clarification_rounds
        self._sessions: dict[tuple[str, str], AgentSessionState] = {}
        self._answer_generator = AnswerGenerator(
            model=llm_model,
            api_key=llm_api_key,
            base_url=llm_base_url,
        )
        self._llm_model = llm_model
        self._llm_api_key = llm_api_key or os.getenv("FINANCE_RAG_LLM_API_KEY") or os.getenv("OPENAI_API_KEY", "")
        self._llm_base_url = llm_base_url or os.getenv("FINANCE_RAG_LLM_BASE_URL", "")
        self._react_enabled = False
        self._react_agent_cls: type[Any] | None = None
        self._function_tool_cls: type[Any] | None = None
        self._react_llm: Any = None
        self._init_react_runtime()

    def chat(self, user_id: str, query: str, session_id: str = "default") -> AgentResponse:
        session_key = (user_id, session_id)
        session_state = self._sessions.setdefault(session_key, AgentSessionState())
        query = query.strip()
        LOGGER.info("Chat start user_id=%s session_id=%s query=%s", user_id, session_id, _truncate(query))

        if session_state.pending_query:
            query = self._merge_clarification(session_state.pending_query, query)
            clarified_dimension = self.clarification_policy.trigger_to_dimension(session_state.pending_trigger_code)
            if clarified_dimension:
                session_state.clarified_dimensions.add(clarified_dimension)
            LOGGER.info(
                "Merged clarification reply trigger=%s clarified_dimension=%s",
                session_state.pending_trigger_code,
                clarified_dimension or "none",
            )
            session_state.pending_query = ""
            session_state.pending_trigger_code = ""

        memory_record = self.memory.capture_from_message(user_id, query)
        LOGGER.info(
            "Loaded memory preference_keys=%s semantic_memory_count=%s",
            sorted(memory_record.preferences.keys()),
            len(memory_record.semantic_memories),
        )

        if self.enable_hitl and session_state.clarification_rounds < self.max_clarification_rounds:
            pre_check = self.clarification_policy.check_pre_retrieval(
                query,
                memory_record,
                session_state.clarified_dimensions,
            )
            if pre_check.needs_clarification:
                LOGGER.info("Pre-retrieval clarification triggered code=%s", pre_check.trigger_code)
                return self._build_clarification_response(session_state, query, pre_check)

        turn = AgentTurnContext(
            user_id=user_id,
            session_id=session_id,
            query=query,
            memory_record=memory_record,
        )
        message = ""

        if self._react_enabled:
            message = self._run_react_turn(turn)

        if turn.plan is None:
            turn.plan = self._build_plan(query, memory_record)
            LOGGER.info("Plan ready retrieval_query=%s", _truncate(turn.plan.retrieval_query))

        if turn.retrieval is None:
            turn.retrieval = self.retriever.retrieve(turn.plan.retrieval_query)
            LOGGER.info(
                "Retrieval completed strategy=%s documents=%s chunks=%s",
                turn.retrieval.strategy,
                len(turn.retrieval.documents),
                len(turn.retrieval.chunks),
            )

        if self.enable_hitl and session_state.clarification_rounds < self.max_clarification_rounds:
            post_check = self.clarification_policy.check_post_retrieval(query, turn.retrieval, memory_record)
            if post_check.needs_clarification:
                LOGGER.info("Post-retrieval clarification triggered code=%s", post_check.trigger_code)
                return self._build_clarification_response(session_state, query, post_check, plan=turn.plan)

        session_state.clarification_rounds = 0
        session_state.clarified_dimensions.clear()

        if not message.strip():
            LOGGER.info("Using fallback answer generator")
            message = self._answer_generator.generate(
                query=query,
                memory_record=memory_record,
                plan=turn.plan,
                retrieval=turn.retrieval,
            )

        sources = [str(document.path) for document in turn.retrieval.documents]
        return AgentResponse(
            message=message,
            needs_user_input=False,
            sources=sources,
            plan=turn.plan,
        )

    def _init_react_runtime(self) -> None:
        if not self._llm_api_key:
            LOGGER.info("ReActAgent disabled because no LLM API key is configured")
            return

        try:
            from llama_index.core.agent import ReActAgent
            from llama_index.core.tools import FunctionTool
            from llama_index.llms.openai import OpenAI as LlamaOpenAI
        except Exception:
            LOGGER.exception("Failed to initialize LlamaIndex ReAct runtime")
            return

        try:
            self._react_llm = LlamaOpenAI(
                model=self._llm_model,
                api_key=self._llm_api_key,
                api_base=self._llm_base_url or None,
                temperature=0.1,
                timeout=180.0,
                max_retries=2,
            )
        except Exception:
            LOGGER.exception("Failed to create LlamaIndex OpenAI client for ReActAgent")
            return

        self._react_agent_cls = ReActAgent
        self._function_tool_cls = FunctionTool
        self._react_enabled = True
        LOGGER.info("LlamaIndex ReActAgent enabled model=%s", self._llm_model)

    def _run_react_turn(self, turn: AgentTurnContext) -> str:
        if not self._react_enabled or self._react_agent_cls is None or self._function_tool_cls is None:
            return ""

        tools = self._build_react_tools(turn)
        system_prompt = self._build_react_system_prompt(turn.memory_record)
        agent = self._react_agent_cls(
            name="FinanceRAGReActAgent",
            description="Financial analysis agent for annual report QA with memory and retrieval tools.",
            system_prompt=system_prompt,
            tools=tools,
            llm=self._react_llm,
            streaming=False,
            verbose=False,
            timeout=180.0,
            early_stopping_method="generate",
        )

        try:
            LOGGER.info("Running ReActAgent for query=%s", _truncate(turn.query))
            result = asyncio.run(agent.run(user_msg=turn.query, max_iterations=6))
        except Exception:
            LOGGER.exception("ReActAgent execution failed")
            return ""

        message = str(result).strip()
        LOGGER.info(
            "ReActAgent finished has_plan=%s has_retrieval=%s response_chars=%s",
            turn.plan is not None,
            turn.retrieval is not None,
            len(message),
        )
        return message

    def _build_react_tools(self, turn: AgentTurnContext) -> list[Any]:
        function_tool = self._function_tool_cls

        def get_user_memory() -> str:
            payload = {
                "preferences": turn.memory_record.preferences,
                "semantic_memories": turn.memory_record.semantic_memories,
            }
            LOGGER.info(
                "Tool get_user_memory preference_keys=%s semantic_memory_count=%s",
                sorted(turn.memory_record.preferences.keys()),
                len(turn.memory_record.semantic_memories),
            )
            return json.dumps(payload, ensure_ascii=False, indent=2)

        def build_agent_plan(query: str) -> str:
            turn.plan = self._build_plan(query.strip() or turn.query, turn.memory_record)
            LOGGER.info("Tool build_agent_plan retrieval_query=%s", _truncate(turn.plan.retrieval_query))
            return json.dumps(turn.plan.to_dict(), ensure_ascii=False, indent=2)

        def retrieve_financial_evidence(retrieval_query: str) -> str:
            effective_query = retrieval_query.strip() or (turn.plan.retrieval_query if turn.plan else turn.query)
            if turn.plan is None:
                turn.plan = self._build_plan(turn.query, turn.memory_record)
            turn.retrieval = self.retriever.retrieve(effective_query)
            LOGGER.info(
                "Tool retrieve_financial_evidence strategy=%s documents=%s chunks=%s",
                turn.retrieval.strategy,
                len(turn.retrieval.documents),
                len(turn.retrieval.chunks),
            )
            return json.dumps(_summarize_retrieval(turn.retrieval), ensure_ascii=False, indent=2)

        return [
            function_tool.from_defaults(
                fn=get_user_memory,
                name="get_user_memory",
                description=(
                    "Read the current user's structured preferences and Mem0 semantic memories. "
                    "Call this once before planning."
                ),
            ),
            function_tool.from_defaults(
                fn=build_agent_plan,
                name="build_agent_plan",
                description=(
                    "Build a financial analysis plan from the user's query. "
                    "Always call this before retrieval and use the returned retrieval_query."
                ),
            ),
            function_tool.from_defaults(
                fn=retrieve_financial_evidence,
                name="retrieve_financial_evidence",
                description=(
                    "Retrieve financial evidence from annual reports. "
                    "Always call this with the retrieval_query from build_agent_plan before answering."
                ),
            ),
        ]

    def _build_react_system_prompt(self, memory_record: MemoryRecord) -> str:
        preference_snapshot = json.dumps(memory_record.preferences, ensure_ascii=False)
        semantic_memory = "\n".join(f"- {item}" for item in memory_record.semantic_memories) or "- None"
        return (
            "You are a finance RAG agent built with LlamaIndex ReActAgent.\n"
            "You answer questions about Standard Chartered and Citi annual reports only.\n"
            "You must rely on retrieved evidence instead of prior knowledge.\n"
            "For every user request, follow this tool order before answering:\n"
            "1. Call get_user_memory exactly once.\n"
            "2. Call build_agent_plan exactly once.\n"
            "3. Call retrieve_financial_evidence at least once using the retrieval_query from the plan.\n"
            "4. Then write the final answer in the user's preferred style.\n"
            "If the retrieved evidence is weak or incomplete, say that clearly instead of fabricating.\n"
            "Cite bank, year, and page number whenever the retrieval payload contains them.\n"
            "Prefer Markdown output and use a Markdown table when it helps comparisons.\n"
            f"Structured preferences snapshot: {preference_snapshot}\n"
            f"Semantic memories:\n{semantic_memory}"
        )

    def _build_clarification_response(
        self,
        session_state: AgentSessionState,
        query: str,
        clarification: ClarificationResult,
        *,
        plan: AgentPlan | None = None,
    ) -> AgentResponse:
        session_state.pending_query = query
        session_state.pending_trigger_code = clarification.trigger_code
        session_state.clarification_rounds += 1
        return AgentResponse(
            message=clarification.question,
            needs_user_input=True,
            trigger_code=clarification.trigger_code,
            partial_evidence=clarification.partial_evidence,
            plan=plan,
        )

    def _build_plan(self, query: str, memory_record: MemoryRecord) -> AgentPlan:
        preferences = memory_record.preferences
        language = str(preferences.get("language", "zh"))
        output_format = str(preferences.get("output_format", "markdown"))
        answer_style = str(preferences.get("answer_style", "detailed"))
        caliber = str(preferences.get("caliber", "reported"))
        preferred_metrics = _split_csv(preferences.get("preferred_metrics", ""))
        expected_entities = _normalize_entities(query, preferences)
        expected_years = _normalize_years(query, preferences)

        enriched_terms: list[str] = [query]
        if expected_entities:
            enriched_terms.append(" ".join(expected_entities))
        if expected_years:
            enriched_terms.append(" ".join(expected_years))
            if any(token in query.lower() for token in ("growth", "同比", "增长")) and len(expected_years) == 1:
                year = expected_years[0]
                if year.isdigit():
                    enriched_terms.append(str(int(year) - 1))
        enriched_terms.extend(_expand_metrics(preferred_metrics, caliber))
        retrieval_query = " ".join(dict.fromkeys(term for term in enriched_terms if term)).strip()

        return AgentPlan(
            original_query=query,
            retrieval_query=retrieval_query,
            language=language,
            output_format=output_format,
            answer_style=answer_style,
            caliber=caliber,
            preferred_metrics=preferred_metrics,
            expected_entities=expected_entities,
            expected_years=expected_years,
        )

    @staticmethod
    def _merge_clarification(pending_query: str, user_reply: str) -> str:
        return f"{pending_query}\nClarification: {user_reply}"


class AnswerGenerator:
    def __init__(self, *, model: str, api_key: str, base_url: str) -> None:
        self.model = model
        self.api_key = api_key or os.getenv("FINANCE_RAG_LLM_API_KEY") or os.getenv("OPENAI_API_KEY", "")
        self.base_url = base_url or os.getenv("FINANCE_RAG_LLM_BASE_URL", "")
        self._client = None
        if self.api_key:
            try:
                from openai import OpenAI
            except ImportError:
                self._client = None
            else:
                self._client = OpenAI(api_key=self.api_key, base_url=self.base_url or None)

    def generate(
        self,
        *,
        query: str,
        memory_record: MemoryRecord,
        plan: AgentPlan,
        retrieval: RetrievalResult,
    ) -> str:
        if self._client is not None:
            try:
                return self._generate_with_llm(query=query, memory_record=memory_record, plan=plan, retrieval=retrieval)
            except Exception:
                LOGGER.exception("Fallback OpenAI answer generation failed")
        return self._generate_fallback(query=query, memory_record=memory_record, plan=plan, retrieval=retrieval)

    def _generate_with_llm(
        self,
        *,
        query: str,
        memory_record: MemoryRecord,
        plan: AgentPlan,
        retrieval: RetrievalResult,
    ) -> str:
        semantic_memory = "\n".join(f"- {item}" for item in memory_record.semantic_memories) or "- None"
        evidence_lines = []
        for chunk in retrieval.chunks[:8]:
            metric_text = ", ".join(chunk.metric_tags) if chunk.metric_tags else "none"
            evidence_lines.append(
                f"- {chunk.bank} {chunk.year} {chunk.page_label} "
                f"[{chunk.chunk_kind}; metrics={metric_text}]: {chunk.excerpt}"
            )
        evidence_text = "\n".join(evidence_lines) or "- No evidence retrieved."
        system_prompt = (
            "You are a financial analyst assistant.\n"
            f"Language: {plan.language}\n"
            f"Output format: {plan.output_format}\n"
            f"Answer style: {plan.answer_style}\n"
            f"Financial caliber: {plan.caliber}\n"
            f"Preferred metrics: {', '.join(plan.preferred_metrics) or 'none'}\n"
            "Always cite bank, year, and page number when evidence exists.\n"
            "If evidence is insufficient, say so instead of fabricating.\n"
            "If answer_style is conclusion_first, start with a direct conclusion.\n"
            "If output_format is markdown_table and comparison is possible, use a markdown table.\n"
            f"Semantic memory:\n{semantic_memory}"
        )
        user_prompt = (
            f"User question:\n{query}\n\n"
            f"Retrieval plan:\n{plan.to_dict()}\n\n"
            f"Retrieved evidence:\n{evidence_text}\n"
        )
        response = self._client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.2,
        )
        return response.choices[0].message.content or self._generate_fallback(
            query=query,
            memory_record=memory_record,
            plan=plan,
            retrieval=retrieval,
        )

    def _generate_fallback(
        self,
        *,
        query: str,
        memory_record: MemoryRecord,
        plan: AgentPlan,
        retrieval: RetrievalResult,
    ) -> str:
        lines: list[str] = []
        if plan.answer_style == "conclusion_first":
            lines.append("## 结论")
            lines.append("当前回答基于已检索到的证据生成；如需更精确结论，请进一步限定指标和年份。")
            lines.append("")

        lines.append("## 问题")
        lines.append(query)
        lines.append("")
        lines.append("## 当前偏好")
        lines.append(f"- 语言: `{plan.language}`")
        lines.append(f"- 输出格式: `{plan.output_format}`")
        lines.append(f"- 回答风格: `{plan.answer_style}`")
        lines.append(f"- 利润口径: `{plan.caliber}`")
        if plan.preferred_metrics:
            lines.append(f"- 关注指标: `{', '.join(plan.preferred_metrics)}`")
        if memory_record.semantic_memories:
            lines.append("- 语义记忆:")
            for item in memory_record.semantic_memories:
                lines.append(f"  - {item}")

        lines.append("")
        lines.append("## 检索结果")
        lines.append(f"- 策略: `{retrieval.strategy}`")
        lines.append(f"- 文档数: {len(retrieval.documents)}")
        lines.append(f"- 证据块数: {len(retrieval.chunks)}")
        lines.append("")
        lines.append("## 证据")
        if retrieval.chunks:
            for chunk in retrieval.chunks[:8]:
                lines.append(f"- {chunk.bank} {chunk.year} {chunk.page_label}: {chunk.excerpt}")
        else:
            lines.append("- 没有找到可用证据。")

        lines.append("")
        lines.append("## 来源")
        for document in retrieval.documents:
            lines.append(f"- {document.bank} {document.year}: `{document.path}`")
        if not retrieval.documents:
            lines.append("- 无来源。")
        return "\n".join(lines)


def _summarize_retrieval(retrieval: RetrievalResult) -> dict[str, object]:
    return {
        "strategy": retrieval.strategy,
        "documents": [
            {
                "bank": document.bank,
                "year": document.year,
                "source_type": document.source_type,
                "path": str(document.path),
            }
            for document in retrieval.documents
        ],
        "chunks": [
            {
                "bank": chunk.bank,
                "year": chunk.year,
                "page_label": chunk.page_label,
                "metric_tags": chunk.metric_tags,
                "score": chunk.score,
                "excerpt": chunk.excerpt,
            }
            for chunk in retrieval.chunks[:6]
        ],
    }


def _truncate(value: str, limit: int = 160) -> str:
    compact = re.sub(r"\s+", " ", value).strip()
    if len(compact) <= limit:
        return compact
    return compact[: limit - 3] + "..."


def _split_csv(raw_value: object) -> list[str]:
    if isinstance(raw_value, str):
        return [item.strip() for item in raw_value.split(",") if item.strip()]
    return []


def _normalize_entities(query: str, preferences: dict[str, object]) -> list[str]:
    lowered = query.lower()
    entities: list[str] = []
    if "standard chartered" in lowered or re.search(r"(?<![a-z])sc(?![a-z])", lowered):
        entities.append("Standard Chartered")
    if "citi" in lowered or "citigroup" in lowered:
        entities.append("Citi")
    if entities:
        return entities

    preferred = str(preferences.get("preferred_entities", ""))
    if "standard chartered" in preferred:
        entities.append("Standard Chartered")
    if "citi" in preferred:
        entities.append("Citi")
    return entities


def _normalize_years(query: str, preferences: dict[str, object]) -> list[str]:
    years = re.findall(r"\b20\d{2}\b", query)
    if years:
        return years
    preferred_year = str(preferences.get("preferred_year", "")).strip()
    return [preferred_year] if preferred_year else []


def _expand_metrics(metrics: list[str], caliber: str) -> list[str]:
    expanded: list[str] = []
    if "revenue" in metrics:
        expanded.append("operating income total revenues net of interest expense")
    if "net_profit" in metrics:
        if caliber == "underlying":
            expanded.append("underlying profit adjusted net income")
        elif caliber == "adjusted":
            expanded.append("adjusted net income")
        else:
            expanded.append("reported profit attributable ordinary shareholders Citigroup net income")
    if "cet1" in metrics:
        expanded.append("cet1 common equity tier 1 capital ratio")
    if "rote" in metrics:
        expanded.append("rote return on tangible equity")
    return expanded
