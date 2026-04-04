from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import uuid

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from finance_rag.config import AppSettings


def run() -> None:
    try:
        import httpx
        import streamlit as st
    except ImportError as exc:  # pragma: no cover
        raise SystemExit("Streamlit and httpx are required to run the UI.") from exc

    settings = AppSettings()

    st.set_page_config(page_title="Finance RAG", layout="wide")
    st.title("Finance RAG Chatbot")

    _ensure_state()
    session_id = st.session_state.active_session_id
    current_session = st.session_state.chat_sessions[session_id]

    with st.sidebar:
        st.subheader("Connection")
        backend_url = st.text_input("Backend URL", value=settings.backend_url)
        user_id = st.text_input("User ID", value=settings.default_user_id)
        debug_mode = st.checkbox("Show Debug Info", value=False)

        st.divider()
        st.subheader("Sessions")
        if st.button("New Chat", use_container_width=True):
            session_id = _create_session("New Chat")
            st.session_state.active_session_id = session_id
            st.rerun()

        session_options = list(st.session_state.chat_sessions.keys())
        current_index = session_options.index(st.session_state.active_session_id)
        selected_session = st.radio(
            "Conversation List",
            options=session_options,
            index=current_index,
            format_func=lambda item: st.session_state.chat_sessions[item]["title"],
            label_visibility="collapsed",
        )
        if selected_session != st.session_state.active_session_id:
            st.session_state.active_session_id = selected_session
            st.rerun()

        if st.button("Clear Current Chat", use_container_width=True):
            st.session_state.chat_sessions[st.session_state.active_session_id]["messages"] = []
            st.rerun()

    messages = current_session["messages"]
    for item in messages:
        with st.chat_message(item["role"]):
            _render_message_content(item)
            if item["role"] == "assistant":
                _render_assistant_meta(item, debug_mode=debug_mode)

    prompt = st.chat_input("Ask about annual-report summaries, comparisons, or specific metrics")
    if not prompt:
        return

    if not messages:
        current_session["title"] = _session_title_from_prompt(prompt)

    user_message = {"role": "user", "message": prompt}
    current_session["messages"].append(user_message)
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        status_placeholder = st.empty()
        answer_placeholder = st.empty()
        streamed_text = ""
        status_lines: list[str] = []

        try:
            with httpx.stream(
                "POST",
                f"{backend_url.rstrip('/')}/chat/stream",
                json={
                    "user_id": user_id,
                    "session_id": st.session_state.active_session_id,
                    "message": prompt,
                },
                timeout=180.0,
            ) as response:
                response.raise_for_status()
                payload: dict[str, object] | None = None
                for line in response.iter_lines():
                    if not line:
                        continue
                    event = json.loads(line)
                    event_type = event.get("type", "")
                    if event_type == "status":
                        status_lines.append(f"- {event['content']}")
                        status_placeholder.markdown("\n".join(status_lines))
                    elif event_type == "delta":
                        streamed_text += event.get("content", "")
                        answer_placeholder.markdown(streamed_text + "▌")
                    elif event_type == "done":
                        payload = event
                        streamed_text = str(payload.get("message", streamed_text))
                        _render_message_content(
                            {
                                "role": "assistant",
                                "message": streamed_text,
                                "plan": payload.get("plan"),
                            },
                            container=answer_placeholder,
                        )
                        status_placeholder.empty()

                if payload is None:
                    raise RuntimeError("Streaming ended without a final payload.")

        except Exception as exc:
            payload = _fallback_chat_request(backend_url, user_id, st.session_state.active_session_id, prompt)
            streamed_text = str(payload["message"])
            _render_message_content(
                {
                    "role": "assistant",
                    "message": streamed_text,
                    "plan": payload.get("plan"),
                },
                container=answer_placeholder,
            )
            status_placeholder.empty()
            if not streamed_text:
                payload["message"] = f"Backend request failed: {exc}"
                _render_message_content(
                    {
                        "role": "assistant",
                        "message": payload["message"],
                        "plan": payload.get("plan"),
                    },
                    container=answer_placeholder,
                )

        assistant_message = {
            "role": "assistant",
            "message": payload["message"],
            "sources": payload.get("sources", []),
            "trigger_code": payload.get("trigger_code", ""),
            "partial_evidence": payload.get("partial_evidence", ""),
            "plan": payload.get("plan"),
            "needs_user_input": payload.get("needs_user_input", False),
        }
        current_session["messages"].append(assistant_message)
        _render_assistant_meta(assistant_message, debug_mode=debug_mode)


def _ensure_state() -> None:
    import streamlit as st

    if "chat_sessions" not in st.session_state:
        first_id = str(uuid.uuid4())
        st.session_state.chat_sessions = {
            first_id: {
                "title": "New Chat",
                "messages": [],
            }
        }
        st.session_state.active_session_id = first_id
    if "active_session_id" not in st.session_state:
        st.session_state.active_session_id = next(iter(st.session_state.chat_sessions))


def _create_session(title: str) -> str:
    import streamlit as st

    session_id = str(uuid.uuid4())
    st.session_state.chat_sessions[session_id] = {"title": title, "messages": []}
    return session_id


def _session_title_from_prompt(prompt: str, limit: int = 32) -> str:
    compact = " ".join(prompt.strip().split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 3] + "..."


def _render_message_content(item: dict[str, object], *, container: object | None = None) -> None:
    import streamlit as st

    target = container or st
    message = str(item.get("message", ""))
    target.markdown(message)


def _render_assistant_meta(item: dict[str, object], *, debug_mode: bool) -> None:
    import streamlit as st

    if _is_raw_markdown_output(item):
        st.download_button(
            "Download Markdown",
            data=str(item.get("message", "")),
            file_name=_markdown_file_name(str(item.get("message", ""))),
            mime="text/markdown",
            use_container_width=True,
            key=f"download-{_stable_content_key(str(item.get('message', '')))}",
        )
        with st.expander("Rendered Preview"):
            st.markdown(str(item.get("message", "")))

    sources = item.get("sources") or []
    if sources:
        with st.expander("Sources"):
            for source in sources:
                st.code(str(source))

    if debug_mode and item.get("needs_user_input"):
        st.caption("This turn requires more user input.")
    if debug_mode and item.get("partial_evidence"):
        with st.expander("Partial Evidence"):
            st.markdown(str(item["partial_evidence"]))
    if debug_mode and item.get("trigger_code"):
        st.caption(f"Trigger: `{item['trigger_code']}`")
    if debug_mode and item.get("plan"):
        with st.expander("Debug Plan"):
            st.json(item["plan"])


def _is_raw_markdown_output(item: dict[str, object]) -> bool:
    plan = item.get("plan")
    return isinstance(plan, dict) and str(plan.get("output_format", "")) == "markdown"


def _markdown_file_name(message: str) -> str:
    first_line = next((line.strip() for line in message.splitlines() if line.strip()), "finance-rag-answer")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", first_line).strip("-").lower()
    if not slug:
        slug = "finance-rag-answer"
    return f"{slug[:40]}.md"


def _stable_content_key(value: str) -> str:
    return hashlib.sha1(value.encode("utf-8")).hexdigest()[:12]


def _fallback_chat_request(backend_url: str, user_id: str, session_id: str, prompt: str) -> dict[str, object]:
    import httpx

    try:
        response = httpx.post(
            f"{backend_url.rstrip('/')}/chat",
            json={"user_id": user_id, "session_id": session_id, "message": prompt},
            timeout=180.0,
        )
        response.raise_for_status()
        return response.json()
    except Exception as exc:
        return {
            "message": f"Backend request failed: {exc}",
            "needs_user_input": False,
            "sources": [],
            "trigger_code": "",
            "partial_evidence": "",
            "plan": None,
        }


run()
