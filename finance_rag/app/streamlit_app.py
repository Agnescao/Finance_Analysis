from __future__ import annotations

import uuid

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
    st.caption("Streamlit frontend -> FastAPI backend -> agent -> memory/mem0 -> retrieval")

    if "session_id" not in st.session_state:
        st.session_state.session_id = str(uuid.uuid4())
    if "messages" not in st.session_state:
        st.session_state.messages = []

    with st.sidebar:
        st.subheader("Connection")
        backend_url = st.text_input("Backend URL", value=settings.backend_url)
        user_id = st.text_input("User ID", value=settings.default_user_id)
        st.caption(f"Session ID: {st.session_state.session_id}")
        if st.button("Reset Chat"):
            st.session_state.messages = []
            st.session_state.session_id = str(uuid.uuid4())
            st.rerun()

    for item in st.session_state.messages:
        with st.chat_message(item["role"]):
            st.markdown(item["message"])
            if item.get("trigger_code"):
                st.info(f"Clarification trigger: `{item['trigger_code']}`")
            if item.get("partial_evidence"):
                st.caption(item["partial_evidence"])
            if item.get("sources"):
                st.caption("Sources")
                for source in item["sources"]:
                    st.code(source)
            if item.get("plan"):
                with st.expander("Agent Plan"):
                    st.json(item["plan"])

    prompt = st.chat_input("Ask about Standard Chartered and Citi annual reports")
    if not prompt:
        return

    st.session_state.messages.append({"role": "user", "message": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    try:
        response = httpx.post(
            f"{backend_url.rstrip('/')}/chat",
            json={
                "user_id": user_id,
                "session_id": st.session_state.session_id,
                "message": prompt,
            },
            timeout=180.0,
        )
        response.raise_for_status()
        payload = response.json()
    except Exception as exc:
        payload = {
            "message": f"Backend request failed: {exc}",
            "needs_user_input": False,
            "sources": [],
            "trigger_code": "",
            "partial_evidence": "",
            "plan": None,
        }

    assistant_message = {
        "role": "assistant",
        "message": payload["message"],
        "sources": payload.get("sources", []),
        "trigger_code": payload.get("trigger_code", ""),
        "partial_evidence": payload.get("partial_evidence", ""),
        "plan": payload.get("plan"),
    }
    st.session_state.messages.append(assistant_message)

    with st.chat_message("assistant"):
        st.markdown(assistant_message["message"])
        if assistant_message["trigger_code"]:
            st.info(f"Clarification trigger: `{assistant_message['trigger_code']}`")
        if assistant_message["partial_evidence"]:
            st.caption(assistant_message["partial_evidence"])
        if assistant_message["sources"]:
            st.caption("Sources")
            for source in assistant_message["sources"]:
                st.code(source)
        if assistant_message["plan"]:
            with st.expander("Agent Plan"):
                st.json(assistant_message["plan"])


run()
