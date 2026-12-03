"""Streamlit chat client for SmartDesk AI (spec §3, T10).

A thin browser client over the FastAPI backend (:mod:`smartdesk.api.main`). It owns no agent
logic: it POSTs each message to ``/chat``, remembers the ``session_id`` the backend returns
so the whole session's memory (identity capture, human-in-the-loop confirmation, ticket
selection) is carried turn to turn, and renders the reply with a collapsible **Sources**
block when an answer is grounded in the knowledge base.

Run it with::

    uv run smartdesk serve &                 # the FastAPI backend (default :8000)
    uv run streamlit run src/smartdesk/ui/streamlit_app.py

Point it at a non-default backend with ``SMARTDESK_API_URL``. The pure helpers
(:func:`citations_markdown`, :func:`post_chat`) are kept free of Streamlit so they are unit
-testable without a browser session; :func:`run` holds the UI and executes only under
``streamlit run``.
"""

import os
from typing import cast

import httpx

from smartdesk.models import Citation

_DEFAULT_API_URL = "http://localhost:8000"
_GREETING = (
    "Hi! I'm SmartDesk, NovaTech's IT/HR help desk assistant. Ask me a question, "
    "tell me about an issue to raise a ticket, or ask for the status of your tickets."
)


def api_url() -> str:
    """The backend base URL, overridable with ``SMARTDESK_API_URL`` (default localhost:8000)."""
    return os.environ.get("SMARTDESK_API_URL", _DEFAULT_API_URL).rstrip("/")


def citations_markdown(citations: list[Citation]) -> str:
    """Render citations as Markdown bullets for the Sources block (empty string if none)."""
    lines = []
    for citation in citations:
        where = citation.title
        if citation.section:
            where += f" › {citation.section}"
        lines.append(f"- {where}  \n  `{citation.doc_id}`")
    return "\n".join(lines)


def post_chat(
    base_url: str, message: str, session_id: str | None, *, timeout: float = 60.0
) -> dict[str, object]:
    """POST one turn to the backend's ``/chat`` and return the decoded response.

    Raises:
        httpx.HTTPError: on a transport failure or a non-2xx status.
    """
    payload: dict[str, object] = {"message": message}
    if session_id is not None:
        payload["session_id"] = session_id
    response = httpx.post(f"{base_url}/chat", json=payload, timeout=timeout)
    response.raise_for_status()
    result: dict[str, object] = response.json()
    return result


def run() -> None:
    """Render the Streamlit chat UI. Executes only under ``streamlit run`` (see module docs)."""
    import streamlit as st

    st.set_page_config(page_title="SmartDesk AI", page_icon="🛠️")
    st.title("🛠️ SmartDesk AI")
    st.caption("First-line IT/HR help desk — grounded answers, ticket escalation, and status.")

    if "session_id" not in st.session_state:
        st.session_state.session_id = None
    if "messages" not in st.session_state:
        # Each entry: {"role": "user"|"assistant", "text": str, "citations": [Citation, ...]}
        st.session_state.messages = [{"role": "assistant", "text": _GREETING, "citations": []}]

    for turn in st.session_state.messages:
        with st.chat_message(turn["role"]):
            st.markdown(turn["text"])
            if turn["citations"]:
                with st.expander("Sources"):
                    st.markdown(citations_markdown(turn["citations"]))

    prompt = st.chat_input("Ask a question, describe an issue, or check your tickets…")
    if not prompt:
        return

    st.session_state.messages.append({"role": "user", "text": prompt, "citations": []})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        try:
            data = post_chat(api_url(), prompt, st.session_state.session_id)
        except httpx.HTTPError as exc:
            error = f"⚠️ I couldn't reach the backend ({exc}). Is `smartdesk serve` running?"
            st.markdown(error)
            st.session_state.messages.append(
                {"role": "assistant", "text": error, "citations": []}
            )
            return

        st.session_state.session_id = data["session_id"]
        raw_citations = cast("list[object]", data.get("citations", []))
        citations = [Citation.model_validate(c) for c in raw_citations]
        st.markdown(data["reply"])
        if citations:
            with st.expander("Sources"):
                st.markdown(citations_markdown(citations))
        st.session_state.messages.append(
            {"role": "assistant", "text": data["reply"], "citations": citations}
        )


if __name__ == "__main__":
    run()
