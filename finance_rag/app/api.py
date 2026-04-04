from __future__ import annotations

import json
import logging
import re
import sys
import time

from pydantic import BaseModel, Field

from finance_rag.app.factory import build_agent
from finance_rag.config import AppSettings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    datefmt="%H:%M:%S",
    stream=sys.stderr,
)

settings = AppSettings()
agent = build_agent(settings)
LOGGER = logging.getLogger(__name__)

try:
    from fastapi import FastAPI
    from fastapi.responses import StreamingResponse
except ImportError as exc:  # pragma: no cover
    raise SystemExit("FastAPI is not installed in the current environment.") from exc


app = FastAPI(title="Finance RAG API", version="0.1.0")


class ChatRequest(BaseModel):
    user_id: str = Field(default_factory=lambda: settings.default_user_id)
    session_id: str = "default"
    message: str


class ChatResponse(BaseModel):
    message: str
    needs_user_input: bool
    sources: list[str]
    trigger_code: str = ""
    partial_evidence: str = ""
    plan: dict[str, object] | None = None


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    started_at = time.perf_counter()
    LOGGER.info(
        "API /chat start user_id=%s session_id=%s message=%s",
        request.user_id,
        request.session_id,
        _truncate(request.message),
    )
    response = agent.chat(
        user_id=request.user_id,
        query=request.message,
        session_id=request.session_id,
    )
    elapsed_ms = int((time.perf_counter() - started_at) * 1000)
    LOGGER.info(
        "API /chat finished user_id=%s session_id=%s needs_user_input=%s source_count=%s elapsed_ms=%s",
        request.user_id,
        request.session_id,
        response.needs_user_input,
        len(response.sources),
        elapsed_ms,
    )
    return ChatResponse(
        message=response.message,
        needs_user_input=response.needs_user_input,
        sources=response.sources,
        trigger_code=response.trigger_code,
        partial_evidence=response.partial_evidence,
        plan=response.plan.to_dict() if response.plan else None,
    )


@app.post("/chat/stream")
def chat_stream(request: ChatRequest) -> StreamingResponse:
    def generate() -> object:
        started_at = time.perf_counter()
        LOGGER.info(
            "API /chat/stream start user_id=%s session_id=%s message=%s",
            request.user_id,
            request.session_id,
            _truncate(request.message),
        )
        for status in _build_user_facing_statuses(request.message):
            yield json.dumps({"type": "status", "content": status}, ensure_ascii=False) + "\n"

        response = agent.chat(
            user_id=request.user_id,
            query=request.message,
            session_id=request.session_id,
        )

        for chunk in _chunk_text(response.message):
            yield json.dumps({"type": "delta", "content": chunk}, ensure_ascii=False) + "\n"

        elapsed_ms = int((time.perf_counter() - started_at) * 1000)
        LOGGER.info(
            "API /chat/stream finished user_id=%s session_id=%s needs_user_input=%s source_count=%s elapsed_ms=%s",
            request.user_id,
            request.session_id,
            response.needs_user_input,
            len(response.sources),
            elapsed_ms,
        )
        yield json.dumps(
            {
                "type": "done",
                "message": response.message,
                "needs_user_input": response.needs_user_input,
                "sources": response.sources,
                "trigger_code": response.trigger_code,
                "partial_evidence": response.partial_evidence,
                "plan": response.plan.to_dict() if response.plan else None,
            },
            ensure_ascii=False,
        ) + "\n"

    return StreamingResponse(generate(), media_type="application/x-ndjson")


def _build_user_facing_statuses(message: str) -> list[str]:
    lowered = message.lower()
    statuses = ["正在读取当前会话和偏好"]
    if _is_casual_message(lowered):
        statuses.append("识别为普通聊天，不检索年报")
        statuses.append("正在组织回复")
        return statuses

    statuses.append("正在分析问题类型")
    if any(token in lowered for token in ("compare", "comparison", "比较", "对比")):
        statuses.append("正在检索对比所需的年报证据")
    else:
        statuses.append("正在检索相关年报证据")
    statuses.append("正在整理结论、证据和来源")
    return statuses


def _is_casual_message(lowered: str) -> bool:
    casual = {"hello", "hi", "hey", "thanks", "thank you", "你好", "您好", "嗨", "谢谢"}
    report_markers = ("report", "annual report", "10-k", "10k", "summary", "summarize", "compare", "revenue", "profit", "citi", "standard chartered", "年报", "报告", "总结", "比较", "收入", "利润")
    if any(token in lowered for token in report_markers):
        return False
    compact = re.sub(r"[!?.,，。！\s]+", " ", lowered).strip()
    return compact in casual or (len(compact.split()) <= 4 and any(token in compact for token in casual))


def _chunk_text(message: str, chunk_size: int = 48) -> list[str]:
    if not message:
        return []
    return [message[index : index + chunk_size] for index in range(0, len(message), chunk_size)]


def _truncate(value: str, limit: int = 160) -> str:
    compact = re.sub(r"\s+", " ", value).strip()
    if len(compact) <= limit:
        return compact
    return compact[: limit - 3] + "..."
