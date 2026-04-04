from __future__ import annotations

import asyncio
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass, field
import json
import logging
import os
import re
import time
from typing import Any
import warnings

from finance_rag.memory import MemoryRecord, UserPreferenceMemory
from finance_rag.rag import RetrievalResult

from .clarification import ClarificationPolicy, ClarificationResult


LOGGER = logging.getLogger(__name__)

try:
    from pydantic.warnings import PydanticDeprecatedSince20, PydanticDeprecatedSince211
except Exception:  # pragma: no cover
    PydanticDeprecatedSince20 = None
    PydanticDeprecatedSince211 = None

LONG_TERM_PREFERENCE_HINTS = (
    "以后",
    "后续",
    "长期",
    "一直",
    "默认",
    "记住",
    "偏好",
    "from now on",
    "always",
    "remember",
    "prefer",
)

SESSION_PREFERENCE_HINTS = (
    "这次",
    "本次",
    "这一轮",
    "当前会话",
    "暂时",
    "先用",
    "for this answer",
    "for this response",
    "for this session",
    "this time",
    "just this time",
)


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
    session_preferences: dict[str, object] = field(default_factory=dict)


@dataclass(slots=True)
class AgentTurnContext:
    user_id: str
    session_id: str
    query: str
    long_term_memory: MemoryRecord
    session_preferences: dict[str, object]
    effective_memory_record: MemoryRecord
    route_result: str
    new_long_term_preferences: dict[str, str] = field(default_factory=dict)
    new_session_preferences: dict[str, str] = field(default_factory=dict)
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
        started_at = time.perf_counter()
        session_key = (user_id, session_id)
        session_state = self._sessions.setdefault(session_key, AgentSessionState())
        query = query.strip()
        LOGGER.info("Chat start user_id=%s session_id=%s query=%s", user_id, session_id, _truncate(query))

        if session_state.pending_query:
            is_clarification_reply = self.clarification_policy.is_clarification_reply(
                session_state.pending_trigger_code,
                query,
            )
            if _looks_like_standalone_query(query) and not is_clarification_reply:
                LOGGER.info("Detected standalone query while clarification was pending; dropping pending clarification state")
            else:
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

        long_term_memory = self.memory.get_memory(user_id)
        new_long_term_preferences = self._extract_long_term_preference_updates(query)
        new_session_preferences = self._extract_session_preference_updates(query)
        if new_long_term_preferences:
            long_term_memory = self.memory.update_memory(user_id, new_long_term_preferences)
        if new_session_preferences:
            session_state.session_preferences.update(new_session_preferences)
            LOGGER.info(
                "Updated session preferences user_id=%s session_id=%s keys=%s",
                user_id,
                session_id,
                sorted(new_session_preferences.keys()),
            )

        effective_memory_record = self._build_effective_memory_record(long_term_memory, session_state.session_preferences)
        route_result = self._classify_route(query)
        LOGGER.info(
            " Planning context route=%s long_term_keys=%s session_keys=%s effective_keys=%s new_long_term=%s new_session=%s semantic_memory_count=%s",
            route_result,
            sorted(long_term_memory.preferences.keys()),
            sorted(session_state.session_preferences.keys()),
            sorted(effective_memory_record.preferences.keys()),
            sorted(new_long_term_preferences.keys()),
            sorted(new_session_preferences.keys()),
            len(long_term_memory.semantic_memories),
        )

        if _is_casual_chat(query):
            message = _build_casual_response(query, effective_memory_record)
            LOGGER.info(
                "Casual chat detected route=%s response_chars=%s preview=%s",
                route_result,
                len(message),
                _truncate(message),
            )
            return AgentResponse(
                message=message,
                needs_user_input=False,
                sources=[],
                plan=None,
            )

        if self.enable_hitl and session_state.clarification_rounds < self.max_clarification_rounds:
            LOGGER.info(
                "HITL context rounds_used=%s max_rounds=%s clarified_dimensions=%s",
                session_state.clarification_rounds,
                self.max_clarification_rounds,
                sorted(session_state.clarified_dimensions),
            )
            pre_check = self.clarification_policy.check_pre_retrieval(
                query,
                effective_memory_record,
                session_state.clarified_dimensions,
            )
            LOGGER.info(
                "Pre-retrieval HITL evaluated route=%s triggered=%s code=%s",
                route_result,
                pre_check.needs_clarification,
                pre_check.trigger_code or "none",
            )
            if pre_check.needs_clarification:
                return self._build_clarification_response(session_state, query, pre_check)

        turn = AgentTurnContext(
            user_id=user_id,
            session_id=session_id,
            query=query,
            long_term_memory=long_term_memory,
            session_preferences=dict(session_state.session_preferences),
            effective_memory_record=effective_memory_record,
            route_result=route_result,
            new_long_term_preferences=new_long_term_preferences,
            new_session_preferences=new_session_preferences,
        )
        react_message = ""

        if self._react_enabled:
            react_message = self._run_react_turn(turn)
            if react_message.strip() and (turn.plan is None or turn.retrieval is None):
                LOGGER.info(
                    "Discarding ReActAgent draft because required tool chain was not completed has_plan=%s has_retrieval=%s",
                    turn.plan is not None,
                    turn.retrieval is not None,
                )
                react_message = ""

        if turn.plan is None:
            turn.plan = self._build_plan(query, turn.effective_memory_record)
            LOGGER.info(
                "Plan ready route=%s retrieval_query=%s output_format=%s answer_style=%s",
                route_result,
                _truncate(turn.plan.retrieval_query),
                turn.plan.output_format,
                turn.plan.answer_style,
            )

        if turn.retrieval is None:
            turn.retrieval = self.retriever.retrieve(turn.plan.retrieval_query)
            LOGGER.info(
                "Retrieval completed route=%s strategy=%s documents=%s chunks=%s",
                route_result,
                turn.retrieval.strategy,
                len(turn.retrieval.documents),
                len(turn.retrieval.chunks),
            )

        if self.enable_hitl and session_state.clarification_rounds < self.max_clarification_rounds:
            post_check = self.clarification_policy.check_post_retrieval(query, turn.retrieval, turn.effective_memory_record)
            LOGGER.info(
                "Post-retrieval HITL evaluated route=%s triggered=%s code=%s",
                route_result,
                post_check.needs_clarification,
                post_check.trigger_code or "none",
            )
            if post_check.needs_clarification:
                return self._build_clarification_response(session_state, query, post_check, plan=turn.plan)

        session_state.clarification_rounds = 0
        session_state.clarified_dimensions.clear()

        if react_message.strip():
            LOGGER.info(
                "ReAct tool chain completed; regenerating final answer from structured plan and retrieval instead of using raw ReAct prose"
            )
        else:
            LOGGER.info("Using answer generator route=%s", route_result)

        message = self._answer_generator.generate(
            query=query,
            memory_record=turn.effective_memory_record,
            plan=turn.plan,
            retrieval=turn.retrieval,
        )

        sources = [str(document.path) for document in turn.retrieval.documents]
        elapsed_ms = int((time.perf_counter() - started_at) * 1000)
        LOGGER.info(
            "Chat finished route=%s output_format=%s response_chars=%s source_count=%s elapsed_ms=%s preview=%s",
            route_result,
            turn.plan.output_format,
            len(message),
            len(sources),
            elapsed_ms,
            _truncate(message),
        )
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
        system_prompt = self._build_react_system_prompt(turn)
        react_memory = self.memory.get_react_memory(turn.user_id)

        with _suppress_react_pydantic_warnings():
            agent = self._react_agent_cls(
                name="FinanceRAGReActAgent",
                description="Financial analysis agent for annual report QA with memory and retrieval tools.",
                system_prompt=system_prompt,
                tools=tools,
                llm=self._react_llm,
                streaming=False,
            )
        LOGGER.info(
            "ReActAgent created tools=%s has_mem0_memory=%s route=%s",
            [t.metadata.name for t in tools],
            react_memory is not None,
            turn.route_result,
        )

        async def _execute() -> Any:
            run_kwargs: dict[str, Any] = {"user_msg": turn.query}
            if react_memory is not None:
                run_kwargs["memory"] = react_memory
            handler = agent.run(**run_kwargs)
            return await handler

        try:
            LOGGER.info(
                "Running ReActAgent route=%s query=%s has_mem0_memory=%s",
                turn.route_result,
                _truncate(turn.query),
                react_memory is not None,
            )
            with _suppress_react_pydantic_warnings():
                loop = asyncio.new_event_loop()
                try:
                    asyncio.set_event_loop(loop)
                    result = loop.run_until_complete(_execute())
                finally:
                    loop.close()
        except Exception:
            LOGGER.exception("ReActAgent execution failed route=%s", turn.route_result)
            return ""

        message = _extract_react_message(result)
        LOGGER.info(
            "ReActAgent finished route=%s has_plan=%s has_retrieval=%s response_chars=%s preview=%s",
            turn.route_result,
            turn.plan is not None,
            turn.retrieval is not None,
            len(message),
            _truncate(message),
        )
        return message

    def _build_react_tools(self, turn: AgentTurnContext) -> list[Any]:
        function_tool = self._function_tool_cls

        def get_user_memory() -> str:
            payload = {
                "long_term_preferences": turn.long_term_memory.preferences,
                "session_preferences": turn.session_preferences,
                "effective_preferences": turn.effective_memory_record.preferences,
                "semantic_memories": turn.long_term_memory.semantic_memories,
            }
            LOGGER.info(
                "Tool get_user_memory long_term_keys=%s session_keys=%s semantic_memory_count=%s",
                sorted(turn.long_term_memory.preferences.keys()),
                sorted(turn.session_preferences.keys()),
                len(turn.long_term_memory.semantic_memories),
            )
            return json.dumps(payload, ensure_ascii=False, indent=2)

        def build_agent_plan(query: str) -> str:
            turn.plan = self._build_plan(query.strip() or turn.query, turn.effective_memory_record)
            LOGGER.info(
                "Tool build_agent_plan route=%s retrieval_query=%s",
                turn.route_result,
                _truncate(turn.plan.retrieval_query),
            )
            return json.dumps(turn.plan.to_dict(), ensure_ascii=False, indent=2)

        def retrieve_financial_evidence(retrieval_query: str) -> str:
            if turn.plan is None:
                turn.plan = self._build_plan(turn.query, turn.effective_memory_record)
            planned_query = turn.plan.retrieval_query if turn.plan else ""
            tool_query = retrieval_query.strip()
            if tool_query and planned_query and tool_query != planned_query:
                LOGGER.info(
                    "Ignoring tool-supplied retrieval_query override and using planned retrieval_query planned=%s tool=%s",
                    _truncate(planned_query),
                    _truncate(tool_query),
                )
            effective_query = planned_query or tool_query or turn.query
            turn.retrieval = self.retriever.retrieve(effective_query)
            LOGGER.info(
                "Tool retrieve_financial_evidence route=%s retrieval_query=%s strategy=%s documents=%s chunks=%s",
                turn.route_result,
                _truncate(effective_query),
                turn.retrieval.strategy,
                len(turn.retrieval.documents),
                len(turn.retrieval.chunks),
            )
            LOGGER.info(
                "Tool retrieve_financial_evidence top_chunk_excerpts=%s",
                _summarize_chunk_excerpts(turn.retrieval, limit=5),
            )
            return json.dumps(_summarize_retrieval(turn.retrieval), ensure_ascii=False, indent=2)

        return [
            function_tool.from_defaults(
                fn=get_user_memory,
                name="get_user_memory",
                description=(
                    "Read the current user's long-term preferences, session preferences, effective preferences, "
                    "and Mem0 semantic memories. Call this once before planning."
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

    def _build_react_system_prompt(self, turn: AgentTurnContext) -> str:
        long_term_snapshot = json.dumps(turn.long_term_memory.preferences, ensure_ascii=False)
        session_snapshot = json.dumps(turn.session_preferences, ensure_ascii=False)
        effective_snapshot = json.dumps(turn.effective_memory_record.preferences, ensure_ascii=False)
        semantic_memory = "\n".join(f"- {item}" for item in turn.long_term_memory.semantic_memories) or "- None"
        LOGGER.info(
            "Building ReAct system prompt long_term_keys=%s session_keys=%s effective_keys=%s semantic_memory_count=%s",
            sorted(turn.long_term_memory.preferences.keys()),
            sorted(turn.session_preferences.keys()),
            sorted(turn.effective_memory_record.preferences.keys()),
            len(turn.long_term_memory.semantic_memories),
        )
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
            "If output_format is markdown_table, use a Markdown table.\n"
            "If output_format is markdown, return raw Markdown with headings and bullets, and do not default to a table.\n"
            "If the user asks about growth without an explicit year, prefer the latest full-year reported results and treat the prior year as the baseline.\n"
            "For compare or growth questions, include a Calculation Basis section that shows the disclosed figures or percentages for each bank before the conclusion.\n"
            "Prefer exact disclosed percentages over qualitative phrases such as significant or strong whenever the evidence contains a number.\n"
            "Do not substitute RoTE, CET1, or other profitability ratios for net profit growth.\n"
            "If exact net profit growth is unavailable but profit before tax or underlying profit growth is available, label it explicitly as a proxy rather than the requested metric.\n"
            f"Long-term preferences: {long_term_snapshot}\n"
            f"Session preferences: {session_snapshot}\n"
            f"Effective preferences: {effective_snapshot}\n"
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
        LOGGER.info(
            "Returning clarification trigger=%s rounds=%s",
            clarification.trigger_code,
            session_state.clarification_rounds,
        )
        return AgentResponse(
            message=clarification.question,
            needs_user_input=True,
            trigger_code=clarification.trigger_code,
            partial_evidence=clarification.partial_evidence,
            plan=plan,
        )

    def _build_plan(self, query: str, memory_record: MemoryRecord) -> AgentPlan:
        preferences = memory_record.preferences
        language = _resolve_language(query, preferences)
        output_format = _resolve_output_format(query, preferences)
        answer_style = str(preferences.get("answer_style", "conclusion_first"))
        caliber = str(preferences.get("caliber", "reported"))
        preferred_metrics = _resolve_preferred_metrics(query, preferences)
        if _is_summary_request(query):
            preferred_metrics = _with_summary_metric_defaults(preferred_metrics)
        expected_entities = _normalize_entities(query, preferences)
        expected_years = _normalize_years(query, preferences)

        enriched_terms: list[str] = [query]
        if expected_entities:
            enriched_terms.append(" ".join(expected_entities))
        if expected_years:
            enriched_terms.append(" ".join(expected_years))
            if any(token in query.lower() for token in ("growth", "同比", "增长")) and len(expected_years) == 1:
                enriched_terms.append("year over year compared to prior year prior-year baseline")
        elif _is_growth_query(query):
            enriched_terms.append("latest full year annual results 2025 2024 year over year growth")
        if _is_summary_request(query):
            enriched_terms.extend(_summary_retrieval_terms())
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

    def _build_effective_memory_record(
        self,
        long_term_memory: MemoryRecord,
        session_preferences: dict[str, object],
    ) -> MemoryRecord:
        effective_preferences = dict(long_term_memory.preferences)
        effective_preferences.update(session_preferences)
        return MemoryRecord(
            user_id=long_term_memory.user_id,
            preferences=effective_preferences,
            semantic_memories=long_term_memory.semantic_memories,
        )

    def _extract_long_term_preference_updates(self, query: str) -> dict[str, str]:
        if self._is_session_preference_statement(query):
            return {}
        if not self._is_long_term_preference_statement(query):
            return {}
        return self.memory.extract_updates(query)

    def _extract_session_preference_updates(self, query: str) -> dict[str, str]:
        if self._is_long_term_preference_statement(query):
            return {}
        if not self._is_session_preference_statement(query):
            return {}
        return self.memory.extract_updates(query)

    @staticmethod
    def _is_long_term_preference_statement(query: str) -> bool:
        lowered = query.lower()
        return any(token in lowered for token in LONG_TERM_PREFERENCE_HINTS)

    @staticmethod
    def _is_session_preference_statement(query: str) -> bool:
        lowered = query.lower()
        return any(token in lowered for token in SESSION_PREFERENCE_HINTS)

    def _classify_route(self, query: str) -> str:
        lowered = query.lower()
        if _is_casual_chat(query):
            return "casual"
        compare_markers = ("compare", "comparison", "versus", "vs", "对比", "比较")
        years = re.findall(r"\b20\d{2}\b", query)
        entity_count = len(_normalize_entities(query, {}))
        if any(token in lowered for token in compare_markers) or len(years) >= 2 or entity_count >= 2:
            return "numeric_compare"
        if any(token in lowered for token in ("这份报告", "那个报告", "summarize it", "总结一下", "帮我看一下")):
            return "fuzzy"
        return "financial_qa"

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
                LOGGER.exception("Fallback OpenAI answer generation failed model=%s", self.model)
        return self._generate_fallback(query=query, memory_record=memory_record, plan=plan, retrieval=retrieval)

    def _generate_with_llm(
        self,
        *,
        query: str,
        memory_record: MemoryRecord,
        plan: AgentPlan,
        retrieval: RetrievalResult,
    ) -> str:
        started_at = time.perf_counter()
        semantic_memory = "\n".join(f"- {item}" for item in memory_record.semantic_memories) or "- None"
        preference_snapshot = json.dumps(memory_record.preferences, ensure_ascii=False)
        evidence_lines = []
        for chunk in retrieval.chunks[:8]:
            metric_text = ", ".join(chunk.metric_tags) if chunk.metric_tags else "none"
            evidence_lines.append(
                f"- {chunk.bank} {chunk.year} {chunk.page_label} "
                f"[{chunk.chunk_kind}; metrics={metric_text}]: {chunk.excerpt}"
            )
        evidence_text = "\n".join(evidence_lines) or "- No evidence retrieved."
        numeric_snapshot = self._build_metric_snapshot_markdown(retrieval, language=plan.language)
        system_prompt = (
            "You are a financial analyst assistant.\n"
            f"Language: {plan.language}\n"
            f"Output format: {plan.output_format}\n"
            f"Answer style: {plan.answer_style}\n"
            f"Financial caliber: {plan.caliber}\n"
            f"Preferred metrics: {', '.join(plan.preferred_metrics) or 'none'}\n"
            f"Effective preferences: {preference_snapshot}\n"
            "Always cite bank, year, and page number when evidence exists.\n"
            "If evidence is insufficient, say so instead of fabricating.\n"
            "Do not expose retrieval plans, trigger codes, or internal tool workflow.\n"
            "Write finance answers in this order: short conclusion first, then key evidence, then sources.\n"
            "If answer_style is conclusion_first, start with a direct conclusion section.\n"
            "If output_format is markdown_table and comparison is possible, use a markdown table.\n"
            "If output_format is markdown, return raw Markdown and do not default to a table unless the user explicitly requested one.\n"
            "If the question asks for growth without an explicit year, use the latest full-year growth disclosed in the evidence and treat the prior year as the comparison base.\n"
            "For compare or growth questions, include a Calculation Basis section that shows the disclosed figures or percentages for each bank before the conclusion.\n"
            "Prefer exact disclosed percentages over qualitative phrases such as significant or strong whenever the evidence contains a number.\n"
            "Do not substitute RoTE, CET1, or other profitability ratios for net profit growth.\n"
            "If exact net profit growth is unavailable but profit before tax or underlying profit growth is available, label it explicitly as a proxy rather than the requested metric.\n"
            "If the user asks for an annual-report summary, organize the answer by bank and prioritize concrete metrics such as revenue, profit, CET1, RoTE, capital, and asset quality before generic narrative.\n"
            "For annual-report summaries, include a metric snapshot for each bank and preserve exact disclosed figures such as growth rates, dollar amounts, cost of credit, CET1, and RoTE when available.\n"
            "When the evidence contains an exact number, do not rewrite it as a vague phrase like stable, solid, or improved.\n"
            "For summary questions, avoid low-signal accounting, related-party, tax, or post-balance-sheet details unless they are explicitly asked for.\n"
            f"Semantic memory:\n{semantic_memory}"
        )
        user_prompt = (
            f"User question:\n{query}\n\n"
            f"Retrieval plan:\n{plan.to_dict()}\n\n"
            f"Retrieved evidence:\n{evidence_text}\n\n"
            f"Structured numeric evidence:\n{numeric_snapshot or '- None'}\n"
        )
        LOGGER.info(
            "Answer generation start model=%s output_format=%s evidence_chunks=%s system_prompt_chars=%s user_prompt_chars=%s temperature=%s",
            self.model,
            plan.output_format,
            len(retrieval.chunks),
            len(system_prompt),
            len(user_prompt),
            0.2,
        )
        response = self._client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.2,
        )
        message = self._extract_generated_text(response)
        if not message.strip():
            LOGGER.info("Answer generation returned empty content; using fallback")
            return self._generate_fallback(
                query=query,
                memory_record=memory_record,
                plan=plan,
                retrieval=retrieval,
            )
        elapsed_ms = int((time.perf_counter() - started_at) * 1000)
        LOGGER.info(
            "Answer generation finished model=%s output_format=%s response_chars=%s elapsed_ms=%s preview=%s",
            self.model,
            plan.output_format,
            len(message),
            elapsed_ms,
            _truncate(message),
        )
        return self._ensure_numeric_summary_response(message, query=query, plan=plan, retrieval=retrieval)

    def _extract_generated_text(self, response: object) -> str:
        if isinstance(response, str):
            if response.strip().lower().startswith(("<!doctype", "<html")):
                LOGGER.warning("LLM returned HTML instead of content; treating as empty response chars=%s", len(response))
                return ""
            LOGGER.info("LLM response parsed via path=raw_string chars=%s", len(response))
            return response
        choices = getattr(response, "choices", None)
        if choices:
            first = choices[0]
            message = getattr(first, "message", None)
            content = getattr(message, "content", None)
            if isinstance(content, str):
                LOGGER.info("LLM response parsed via path=choices[0].message.content chars=%s", len(content))
                return content
            if isinstance(content, list):
                parts = [str(getattr(item, "text", "")) for item in content if getattr(item, "text", "")]
                text = "\n".join(parts).strip()
                LOGGER.info("LLM response parsed via path=choices[0].message.content_list chars=%s", len(text))
                return text
        if isinstance(response, dict):
            response_choices = response.get("choices")
            if isinstance(response_choices, list) and response_choices:
                choice = response_choices[0]
                if isinstance(choice, dict):
                    content = ((choice.get("message") or {}).get("content"))
                    if isinstance(content, str):
                        LOGGER.info("LLM response parsed via path=dict_choices chars=%s", len(content))
                        return content
            output_text = response.get("output_text")
            if isinstance(output_text, str):
                LOGGER.info("LLM response parsed via path=dict_output_text chars=%s", len(output_text))
                return output_text
        output_text = getattr(response, "output_text", None)
        if isinstance(output_text, str):
            LOGGER.info("LLM response parsed via path=attr_output_text chars=%s", len(output_text))
            return output_text
        LOGGER.warning("Unrecognized LLM response type=%s", type(response).__name__)
        return ""


    def _ensure_numeric_summary_response(
        self,
        message: str,
        *,
        query: str,
        plan: AgentPlan,
        retrieval: RetrievalResult,
    ) -> str:
        if not _is_summary_request(query):
            return message

        metric_snapshot = self._build_metric_snapshot_markdown(retrieval, language=plan.language)
        if not metric_snapshot:
            return message
        if self._count_financial_number_signals(message) >= 2:
            return message
        return f"{metric_snapshot}\n\n{message}"

    def _generate_bank_summary_markdown(self, *, plan: AgentPlan, retrieval: RetrievalResult) -> str:
        sections = self._build_bank_dimension_sections(retrieval)
        if not sections:
            return ""

        title = self._build_overview_title(plan, summary=True)
        lines: list[str] = [title]
        ordered_banks = plan.expected_entities or list(sections.keys())
        visible_banks = [bank for bank in ordered_banks if sections.get(bank)]
        single_bank = len(visible_banks) == 1
        for bank in ordered_banks:
            bank_sections = sections.get(bank, {})
            if not bank_sections:
                continue
            lines.append("")
            if single_bank:
                lines.append("## 关键指标" if plan.language == "zh" else "## Key Metrics")
            else:
                year_label = plan.expected_years[0] if plan.expected_years else next(iter(_years_for_bank(bank, retrieval)), "")
                bank_title = f"## {year_label}年{bank}年报总结" if plan.language == "zh" and year_label else f"## {bank}"
                lines.append(bank_title)
            for dimension in _summary_dimension_order():
                facts = bank_sections.get(dimension, [])
                if not facts:
                    continue
                lines.append(f"### {_dimension_label(dimension, plan.language)}")
                lines.extend(facts[:2])
        return "\n".join(lines)

    def _generate_dimension_compare_markdown(self, *, plan: AgentPlan, retrieval: RetrievalResult) -> str:
        sections = self._build_bank_dimension_sections(retrieval)
        if not sections:
            return ""

        title = self._build_overview_title(plan, summary=False)
        lines: list[str] = [title]
        banks = plan.expected_entities or list(sections.keys())
        dimensions = _requested_compare_dimensions(plan.preferred_metrics, retrieval)
        for dimension in dimensions:
            lines.append("")
            lines.append(f"## {_dimension_label(dimension, plan.language)}")
            for bank in banks:
                facts = sections.get(bank, {}).get(dimension, [])
                if facts:
                    lines.append(f"### {bank}")
                    lines.extend(facts[:2])
                else:
                    fallback = "当前证据未提取到明确数值。" if plan.language == "zh" else "No exact disclosed figure was extracted."
                    lines.append(f"### {bank}")
                    lines.append(f"- {fallback}")
        return "\n".join(lines)

    def _build_bank_dimension_sections(self, retrieval: RetrievalResult) -> dict[str, dict[str, list[str]]]:
        sections: dict[str, dict[str, list[str]]] = {}
        seen: set[str] = set()
        for chunk in retrieval.chunks[:8]:
            bank_sections = sections.setdefault(chunk.bank, {})
            dimensions = _dimensions_for_chunk(chunk)
            facts = self._extract_numeric_clauses(chunk.excerpt, max_clauses=2)
            for dimension in dimensions:
                dimension_lines = bank_sections.setdefault(dimension, [])
                for fact in facts:
                    signature = f"{chunk.bank}|{dimension}|{fact.lower()}"
                    if signature in seen:
                        continue
                    seen.add(signature)
                    dimension_lines.append(f"- {fact}（{chunk.bank}, {chunk.year}, {chunk.page_label}）")
        return sections

    def _build_overview_title(self, plan: AgentPlan, *, summary: bool) -> str:
        years = "、".join(plan.expected_years) if plan.expected_years else ""
        banks = "与".join(plan.expected_entities) if plan.expected_entities else "银行"
        if plan.language == "zh":
            suffix = "年报总结" if summary else "财务对比"
            prefix = f"{years}年" if years and len(years) == 4 else (f"{years}" if years else "")
            return f"# {prefix}{banks}{suffix}"
        suffix = "Annual Report Summary" if summary else "Financial Comparison"
        return f"# {years} {banks} {suffix}".strip()

    def _build_metric_snapshot_markdown(
        self,
        retrieval: RetrievalResult,
        *,
        language: str,
        max_facts_per_bank: int = 3,
    ) -> str:
        bank_order: list[str] = []
        facts_by_bank: dict[str, list[str]] = {}
        seen_facts: set[str] = set()

        for chunk in retrieval.chunks[:8]:
            if chunk.bank not in facts_by_bank:
                facts_by_bank[chunk.bank] = []
                bank_order.append(chunk.bank)
            metric_label = self._format_metric_label(chunk.metric_tags, language=language)
            for clause in self._extract_numeric_clauses(chunk.excerpt):
                fact = f"- {metric_label}: {clause} ({chunk.year} {chunk.page_label})"
                signature = f"{chunk.bank}|{clause.lower()}"
                if signature in seen_facts:
                    continue
                seen_facts.add(signature)
                facts_by_bank[chunk.bank].append(fact)

        if not bank_order:
            return ""

        heading = "## 关键指标速览" if language == "zh" else "## Metric Snapshot"
        lines: list[str] = [heading]
        for bank in bank_order:
            facts = facts_by_bank.get(bank, [])
            if not facts:
                continue
            lines.append(f"### {bank}")
            lines.extend(facts[:max_facts_per_bank])
        return "\n".join(lines) if len(lines) > 1 else ""

    def _extract_numeric_clauses(self, text: str, *, max_clauses: int = 2) -> list[str]:
        compact = re.sub(r"\s+", " ", text).strip()
        if not compact:
            return []

        clauses = [part.strip(" .;") for part in re.split(r"(?<=[.;])\s+", compact) if part.strip()]
        selected: list[str] = []
        for clause in clauses:
            lowered = clause.lower()
            if not self._has_financial_number_signal(clause):
                continue
            if self._looks_like_low_signal_numeric_clause(lowered):
                continue
            selected.append(clause)
            if len(selected) >= max_clauses:
                break

        if selected:
            return selected
        if self._has_financial_number_signal(compact) and not self._looks_like_low_signal_numeric_clause(compact.lower()):
            return [compact]
        return []

    @staticmethod
    def _has_financial_number_signal(text: str) -> bool:
        return bool(
            re.search(
                r"(\$ ?\d[\d.,]*|\d[\d.,]* ?%|\d[\d.,]* ?bps|\d[\d.,]* basis points|\d[\d.,]* (?:billion|million|bn|m))",
                text,
                flags=re.IGNORECASE,
            )
        )

    @staticmethod
    def _looks_like_low_signal_numeric_clause(text: str) -> bool:
        noise_tokens = (
            "related party",
            "post balance sheet",
            "unrecognized tax",
            "accounting policy",
            "classifiably managed",
            "codm",
            "non-gaap financial measure",
            "nim:",
            "amounts owed by subsidiary undertakings",
        )
        return any(token in text for token in noise_tokens)

    @staticmethod
    def _format_metric_label(metric_tags: list[str], *, language: str) -> str:
        zh_labels = {
            "revenue": "收入",
            "net_profit": "净利润",
            "profit_before_tax": "税前利润",
            "operating_income": "营业收入",
            "cet1": "CET1",
            "rote": "RoTE",
            "capital": "资本",
            "asset_quality": "资产质量",
            "total_assets": "总资产",
            "loans": "贷款",
            "deposits": "客户存款",
            "shareholder_return": "股东回报",
        }
        en_labels = {
            "revenue": "Revenue",
            "net_profit": "Net profit",
            "profit_before_tax": "Profit before tax",
            "operating_income": "Operating income",
            "cet1": "CET1",
            "rote": "RoTE",
            "capital": "Capital",
            "asset_quality": "Asset quality",
            "total_assets": "Total assets",
            "loans": "Loans",
            "deposits": "Customer deposits",
            "shareholder_return": "Shareholder return",
        }
        mapping = zh_labels if language == "zh" else en_labels
        labels = [mapping[tag] for tag in metric_tags if tag in mapping]
        labels = list(dict.fromkeys(labels))
        if labels:
            return " / ".join(labels[:3])
        return "关键指标" if language == "zh" else "Key metrics"

    @staticmethod
    def _count_financial_number_signals(text: str) -> int:
        return len(
            re.findall(
                r"(\$ ?\d[\d.,]*|\d[\d.,]* ?%|\d[\d.,]* ?bps|\d[\d.,]* basis points|\d[\d.,]* (?:billion|million|bn|m))",
                text,
                flags=re.IGNORECASE,
            )
        )

    def _generate_fallback(
        self,
        *,
        query: str,
        memory_record: MemoryRecord,
        plan: AgentPlan,
        retrieval: RetrievalResult,
    ) -> str:
        LOGGER.info(
            "Using deterministic fallback answer output_format=%s evidence_chunks=%s",
            plan.output_format,
            len(retrieval.chunks),
        )
        lines: list[str] = ["## 结论"]
        if retrieval.chunks:
            summary = _build_evidence_summary(query, retrieval)
            lines.append(summary)
        else:
            lines.append("当前没有检索到足够证据来形成可靠结论。")

        lines.append("")
        lines.append("## 证据")
        metric_snapshot = self._build_metric_snapshot_markdown(retrieval, language=plan.language)
        if metric_snapshot:
            lines.append("")
            lines.append(metric_snapshot)
        if retrieval.chunks:
            for chunk in retrieval.chunks[:5]:
                lines.append(f"- {chunk.bank} {chunk.year} {chunk.page_label}: {chunk.excerpt}")
        else:
            lines.append("- 没有找到可用证据。")

        lines.append("")
        lines.append("## 来源")
        if retrieval.documents:
            for document in retrieval.documents:
                lines.append(f"- {document.bank} {document.year}: `{document.path}`")
        else:
            lines.append("- 无来源。")
        message = "\n".join(lines)
        LOGGER.info(
            "Fallback answer finished output_format=%s response_chars=%s preview=%s",
            plan.output_format,
            len(message),
            _truncate(message),
        )
        return message


def _extract_react_message(result: object) -> str:
    response = getattr(result, "response", None)
    content = getattr(response, "content", None)
    if isinstance(content, str):
        return content.strip()
    if isinstance(result, str):
        return result.strip()
    return str(result).strip()


@contextmanager
def _suppress_react_pydantic_warnings():
    categories = [category for category in (PydanticDeprecatedSince20, PydanticDeprecatedSince211) if category is not None]
    if not categories:
        with nullcontext():
            yield
        return

    with warnings.catch_warnings():
        for category in categories:
            warnings.filterwarnings(
                "ignore",
                category=category,
            )
        warnings.filterwarnings(
            "ignore",
            category=DeprecationWarning,
            message=r"is_running called from within a step; the workflow is always running inside a step\..*",
        )
        yield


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
                "numeric_facts": _extract_numeric_facts_for_tool(chunk.excerpt),
            }
            for chunk in retrieval.chunks[:6]
        ],
    }


def _extract_numeric_facts_for_tool(text: str, *, max_items: int = 2) -> list[str]:
    compact = re.sub(r"\s+", " ", text).strip()
    if not compact:
        return []

    parts = [part.strip(" .;") for part in re.split(r"(?<=[.;])\s+", compact) if part.strip()]
    facts: list[str] = []
    for part in parts:
        if re.search(
            r"(\$ ?\d[\d.,]*|\d[\d.,]* ?%|\d[\d.,]* ?bps|\d[\d.,]* basis points|\d[\d.,]* (?:billion|million|bn|m))",
            part,
            flags=re.IGNORECASE,
        ):
            facts.append(part)
        if len(facts) >= max_items:
            break
    if facts:
        return facts
    if re.search(
        r"(\$ ?\d[\d.,]*|\d[\d.,]* ?%|\d[\d.,]* ?bps|\d[\d.,]* basis points|\d[\d.,]* (?:billion|million|bn|m))",
        compact,
        flags=re.IGNORECASE,
    ):
        return [compact]
    return []


def _summarize_chunk_excerpts(retrieval: RetrievalResult, *, limit: int) -> str:
    top_chunks = retrieval.chunks[:limit]
    if not top_chunks:
        return "none"

    parts: list[str] = []
    for index, chunk in enumerate(top_chunks, start=1):
        metric_tags = ",".join(chunk.metric_tags) if chunk.metric_tags else "-"
        parts.append(
            f"{index}:{chunk.bank} {chunk.year} {chunk.page_label} "
            f"score={chunk.score:.4f} metrics={metric_tags} excerpt={_truncate(chunk.excerpt, 220)}"
        )
    return " | ".join(parts)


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
    years = list(dict.fromkeys(re.findall(r"\b20\d{2}\b", query)))
    if years:
        return years
    if _is_growth_query(query):
        return []
    preferred_year = str(preferences.get("preferred_year", "")).strip()
    return [preferred_year] if preferred_year else []


def _is_growth_query(query: str) -> bool:
    lowered = query.lower()
    return any(token in lowered for token in ("growth", "year over year", "yoy", "同比", "增长", "增速"))


def _is_dimension_compare_request(query: str) -> bool:
    lowered = query.lower()
    if not any(token in lowered for token in ("compare", "comparison", "versus", "vs", "financial situation", "对比", "比较")):
        return False
    return any(
        token in lowered
        for token in (
            "profitability",
            "revenue growth",
            "capital adequacy",
            "asset quality",
            "shareholder return",
            "盈利能力",
            "收入增长",
            "资本充足",
            "资产质量",
            "股东回报",
        )
    )


def _is_summary_request(query: str) -> bool:
    lowered = query.lower()
    return any(token in lowered for token in ("summary", "summarize", "annual report", "年报", "报告", "总结"))


def _summary_dimension_order() -> list[str]:
    return ["revenue_growth", "profitability", "capital_adequacy", "asset_quality", "shareholder_return"]


def _requested_compare_dimensions(preferred_metrics: list[str], retrieval: RetrievalResult) -> list[str]:
    dimensions: list[str] = []
    for metric in preferred_metrics:
        if metric in {"revenue", "operating_income"} and "revenue_growth" not in dimensions:
            dimensions.append("revenue_growth")
        if metric in {"net_profit", "profit_before_tax", "rote", "roe", "roa"} and "profitability" not in dimensions:
            dimensions.append("profitability")
        if metric in {"cet1", "capital"} and "capital_adequacy" not in dimensions:
            dimensions.append("capital_adequacy")
        if metric in {"asset_quality"} and "asset_quality" not in dimensions:
            dimensions.append("asset_quality")
        if metric in {"shareholder_return"} and "shareholder_return" not in dimensions:
            dimensions.append("shareholder_return")
    if dimensions:
        return dimensions

    inferred: list[str] = []
    for chunk in retrieval.chunks:
        for dimension in _dimensions_for_chunk(chunk):
            if dimension not in inferred:
                inferred.append(dimension)
    return [dimension for dimension in _summary_dimension_order() if dimension in inferred] or _summary_dimension_order()[:4]


def _dimension_label(dimension: str, language: str) -> str:
    zh = {
        "revenue_growth": "收入增长",
        "profitability": "盈利能力",
        "capital_adequacy": "资本充足",
        "asset_quality": "资产质量",
        "shareholder_return": "股东回报",
    }
    en = {
        "revenue_growth": "Revenue Growth",
        "profitability": "Profitability",
        "capital_adequacy": "Capital Adequacy",
        "asset_quality": "Asset Quality",
        "shareholder_return": "Shareholder Return",
    }
    return (zh if language == "zh" else en).get(dimension, dimension)


def _dimensions_for_chunk(chunk: object) -> list[str]:
    tags = set(getattr(chunk, "metric_tags", []) or [])
    excerpt = str(getattr(chunk, "excerpt", "")).lower()
    dimensions: list[str] = []
    if tags & {"revenue", "operating_income"} or any(token in excerpt for token in ("revenue", "operating income")):
        dimensions.append("revenue_growth")
    if tags & {"net_profit", "profit_before_tax", "rote", "roe", "roa"} or any(
        token in excerpt for token in ("net income", "net profit", "profit before tax", "rote", "return on tangible equity")
    ):
        dimensions.append("profitability")
    if tags & {"cet1", "capital"} or any(token in excerpt for token in ("cet1", "capital ratio", "capital")):
        dimensions.append("capital_adequacy")
    if tags & {"asset_quality"} or any(
        token in excerpt for token in ("asset quality", "cost of credit", "credit losses", "credit impairment", "provisions")
    ):
        dimensions.append("asset_quality")
    if tags & {"shareholder_return"} or any(token in excerpt for token in ("dividend", "buyback", "shareholder return")):
        dimensions.append("shareholder_return")
    return list(dict.fromkeys(dimensions))


def _years_for_bank(bank: str, retrieval: RetrievalResult) -> set[str]:
    return {chunk.year for chunk in retrieval.chunks if chunk.bank == bank and str(chunk.year).strip()}


def _resolve_language(query: str, preferences: dict[str, object]) -> str:
    stored = str(preferences.get("language", "")).strip().lower()
    if stored:
        return stored
    query_updates = UserPreferenceMemory.extract_updates(query)
    inferred = str(query_updates.get("language", "")).strip().lower()
    if inferred:
        return inferred
    return "zh"


def _resolve_output_format(query: str, preferences: dict[str, object]) -> str:
    stored = str(preferences.get("output_format", "")).strip()
    if stored:
        return stored
    query_updates = UserPreferenceMemory.extract_updates(query)
    inferred = str(query_updates.get("output_format", "")).strip()
    if inferred:
        return inferred
    return "text"


def _summary_retrieval_terms() -> list[str]:
    return [
        "executive summary financial summary financial highlights summary of selected financial data key performance indicators key financial metrics",
        "revenue operating income net income profit before tax cet1 rote capital capital ratio risk-weighted assets asset quality credit impairment dividend buyback shareholder return",
        "total assets balance sheet assets loans and advances customer loans loan book customer deposits deposit balances",
    ]


def _resolve_preferred_metrics(query: str, preferences: dict[str, object]) -> list[str]:
    query_updates = UserPreferenceMemory.extract_updates(query)
    query_metrics = _split_csv(query_updates.get("preferred_metrics", ""))
    memory_metrics = _split_csv(preferences.get("preferred_metrics", ""))
    return list(dict.fromkeys([*query_metrics, *memory_metrics]))


def _with_summary_metric_defaults(metrics: list[str]) -> list[str]:
    return list(
        dict.fromkeys(
            [
                *metrics,
                "revenue",
                "net_profit",
                "total_assets",
                "loans",
                "deposits",
                "cet1",
                "capital",
                "asset_quality",
                "shareholder_return",
            ]
        )
    )


def _expand_metrics(metrics: list[str], caliber: str) -> list[str]:
    expanded: list[str] = []
    if "revenue" in metrics:
        expanded.append("operating income total revenue total revenues net of interest expense net interest income fee income")
    if "net_profit" in metrics:
        if caliber == "underlying":
            expanded.append("underlying profit underlying profit before tax adjusted net income")
        elif caliber == "adjusted":
            expanded.append("adjusted profit adjusted net income")
        else:
            expanded.append("reported profit net income profit attributable to ordinary shareholders profit before tax")
    if "total_assets" in metrics:
        expanded.append("total assets average assets balance sheet assets")
    if "loans" in metrics:
        expanded.append("gross loans loans and advances loans and advances to customers customer loans loan book")
    if "deposits" in metrics:
        expanded.append("customer deposits deposits deposit balances")
    if "cet1" in metrics:
        expanded.append("cet1 common equity tier 1 capital ratio")
    if "rote" in metrics:
        expanded.append("rote return on tangible equity")
    if "capital" in metrics:
        expanded.append("capital resources total capital leverage ratio risk-weighted assets")
    if "asset_quality" in metrics:
        expanded.append("asset quality credit impairment loan loss provisions non-performing loans stage 3")
    if "shareholder_return" in metrics:
        expanded.append("dividend dividends buyback buybacks shareholder return share repurchase")
    return expanded


CASUAL_PATTERNS = (
    "hello",
    "hi",
    "hey",
    "thanks",
    "thank you",
    "你好",
    "您好",
    "嗨",
    "在吗",
    "谢谢",
)

REPORT_PATTERNS = (
    "report",
    "annual report",
    "10-k",
    "10k",
    "summary",
    "summarize",
    "compare",
    "comparison",
    "revenue",
    "profit",
    "income",
    "cet1",
    "rote",
    "standard chartered",
    "citi",
    "citigroup",
    "年报",
    "报告",
    "总结",
    "比较",
    "营收",
    "收入",
    "利润",
)


def _is_casual_chat(query: str) -> bool:
    lowered = query.lower().strip()
    if not lowered:
        return True
    if any(token in lowered for token in REPORT_PATTERNS):
        return False
    compact = re.sub(r"[!?.,，。！\s]+", " ", lowered).strip()
    if compact in CASUAL_PATTERNS:
        return True
    if len(compact.split()) <= 4 and any(token in compact for token in CASUAL_PATTERNS):
        return True
    return False


def _looks_like_standalone_query(query: str) -> bool:
    lowered = query.lower().strip()
    if not lowered:
        return False
    if any(token in lowered for token in REPORT_PATTERNS):
        return True
    if len(lowered.split()) >= 6:
        return True
    return False


def _build_casual_response(query: str, memory_record: MemoryRecord) -> str:
    language = str(memory_record.preferences.get("language", "zh"))
    if language == "en" or re.search(r"[a-zA-Z]", query):
        return (
            "Hello. I can help with Standard Chartered and Citi annual reports. "
            "You can ask for a summary, comparison, or specific metrics such as revenue, net profit, CET1, or ROTE."
        )
    return (
        "你好。我可以帮你查看 Standard Chartered 和 Citi 的年报内容。"
        "你可以直接问报告总结、两家对比，或具体指标，比如 revenue、net profit、CET1、ROTE。"
    )


def _build_evidence_summary(query: str, retrieval: RetrievalResult) -> str:
    if not retrieval.chunks:
        return "当前没有足够证据支持明确结论。"

    top_chunks = retrieval.chunks[:3]
    cited_pages = ", ".join(f"{chunk.bank} {chunk.year} {chunk.page_label}" for chunk in top_chunks)
    lowered = query.lower()
    if any(token in lowered for token in ("summary", "summarize", "总结", "概览")):
        return f"已基于最相关的年报片段整理摘要，重点证据来自 {cited_pages}。"
    if any(token in lowered for token in ("compare", "comparison", "比较", "对比")):
        return f"已基于已命中的年报片段形成初步对比，核心证据来自 {cited_pages}。"
    return f"已根据检索到的年报证据给出回答，核心依据来自 {cited_pages}。"
