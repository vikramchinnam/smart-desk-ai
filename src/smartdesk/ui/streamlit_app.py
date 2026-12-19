"""Streamlit chat client for SmartDesk AI (spec §3, T10).

A thin browser client over the FastAPI backend (:mod:`smartdesk.api.main`). It owns no agent
logic: it POSTs each message to ``/chat``, remembers the ``session_id`` the backend returns
so the whole session's memory (identity capture, human-in-the-loop confirmation, ticket
selection) is carried turn to turn, and renders the reply with a collapsible **Sources**
block when an answer is grounded in the knowledge base.

The page is laid out as a console: a header bar (current flow, the session's employee), the
chat on the left, and on the right a **Live trace** of the last turn (route, then each
backend call) and a running **Audit log** of every backend call this session — both built
from the ``route`` and ``trace`` fields ``/chat`` returns (see :mod:`smartdesk.agent.trace`).

Run it with::

    uv run smartdesk serve &                 # the FastAPI backend (default :8000)
    uv run streamlit run src/smartdesk/ui/streamlit_app.py

Point it at a non-default backend with ``SMARTDESK_API_URL``. The pure helpers (citation,
trace and header rendering, :func:`post_chat`) are kept free of Streamlit so they are unit
-testable without a browser session; :func:`run` holds the UI and executes only under
``streamlit run``.
"""

import html
import os
from dataclasses import dataclass
from datetime import datetime
from typing import cast

import httpx

from smartdesk.agent.trace import TraceEvent
from smartdesk.models import Citation

_DEFAULT_API_URL = "http://localhost:8000"
_GREETING = (
    "Hi! I'm SmartDesk, NovaTech's IT/HR help desk assistant. Ask me a question, "
    "tell me about an issue to raise a ticket, or ask for the status of your tickets."
)

# Route (graph node) -> the flow named in the header pill.
_FLOWS = {
    "answer": "Knowledge answer",
    "decline_offer": "Knowledge answer",
    "escalate": "Escalation",
    "confirm": "Escalation",
    "status": "Ticket status",
    "select": "Ticket status",
    "reply": "Ticket reply",
    "confirm_reply": "Ticket reply",
    "smalltalk": "Small talk",
    "out_of_scope": "Out of scope",
}

# Route -> how the router step describes the decision in the live trace.
_ROUTE_DETAIL = {
    "answer": "Routes to the knowledge base",
    "decline_offer": "Ticket offer declined",
    "escalate": "Routes to escalation",
    "confirm": "Follow-up to the ticket draft",
    "status": "Routes to ticket status",
    "select": "Follow-up: picking a ticket",
    "reply": "Routes to a ticket reply",
    "confirm_reply": "Follow-up to the drafted reply",
    "smalltalk": "Greeting: canned reply, no model",
    "out_of_scope": "Out of scope: canned reply, no model",
}

# Component -> the short name shown in the audit log.
_AUDIT_NAMES = {
    "router": "router",
    "assistant_model": "model",
    "knowledge_base": "kb",
    "ticketing": "tickets",
}


@dataclass(frozen=True)
class TraceStep:
    """One box in the live trace: a name, what happened there, and how to draw it."""

    name: str
    detail: str
    ok: bool = True
    routing: bool = False  # drawn dashed, like a gateway: it decides, it doesn't fetch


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


def as_markdown(text: str) -> str:
    """Keep the reply's line breaks: Markdown would otherwise run single-newline lines together
    (e.g. the Reporter / Summary / Description lines of a ticket draft)."""
    return text.replace("\n", "  \n")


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


# -- trace and header formatting (pure) ----------------------------------------------------


def flow_label(route: str | None) -> str:
    """The header pill's name for the flow a turn took ("Ready" before the first turn)."""
    if route is None:
        return "Ready"
    return _FLOWS.get(route, route.replace("_", " ").capitalize())


def _detail_value(detail: str, key: str) -> str | None:
    """The value of ``key=value`` in an event detail, if present."""
    for part in detail.split():
        if part.startswith(f"{key}="):
            return part.split("=", 1)[1]
    return None


def _describe(event: TraceEvent) -> TraceStep:
    """Turn one recorded event into a readable live-trace step."""
    d = event.detail
    who = _detail_value(d, "on_behalf")
    if event.component == "router":
        return TraceStep("SmartDesk router", _ROUTE_DETAIL.get(d, d), routing=True)
    if event.component == "assistant_model" and event.action == "classify":
        name, routing = "Intent classifier", True
        detail = f"Classified as {_detail_value(d, 'intent') or 'unknown'}"
    elif event.component == "assistant_model":
        name, routing = "Answer model", False
        detail = f"Writes from {_detail_value(d, 'passages')} passage(s), cites sources"
    elif event.component == "knowledge_base":
        mode = _detail_value(d, "mode")
        name = {"hybrid": "Knowledge base (dense)", "dense": "Knowledge base (dense only)"}.get(
            mode or "", "Knowledge base"
        )
        routing = False
        hits, top = _detail_value(d, "hits"), _detail_value(d, "top")
        detail = f"{hits} passage(s) · top score {top}" if top else "No matching passages"
        if mode == "dense":
            detail += " · BM25 off"
    else:
        name, routing = "Ticketing", False
        words = d.split()
        ticket = words[0] if words else ""
        refused = len(words) > 1 and words[1] == "refused"  # add_comment returned False
        detail = {
            "create": f"Created {ticket}",
            "list": f"{_detail_value(d, 'tickets')} ticket(s) found",
            "comment": f"Reply to {ticket} refused" if refused else f"Reply added to {ticket}",
        }.get(event.action, event.action)
        if who:
            detail += f", as {who}"
    if not event.ok:
        detail = "Unavailable: replied politely, nothing lost"
    return TraceStep(name, detail, ok=event.ok, routing=routing)


def _bm25_move(move: str, verb: str) -> str:
    """``doc:3>1`` -> "Raised doc 3→1"; a doc dense didn't rank at all reads "Added doc at #1"."""
    doc, _, ranks = move.rpartition(":")
    before, _, after = ranks.partition(">")
    if before == "-":
        return f"added {doc} at #{after}" if not verb else f"Added {doc} at #{after}"
    return f"{verb} {doc} {before}→{after}".strip()


def _bm25_step(event: TraceEvent) -> TraceStep | None:
    """The BM25 box that follows a hybrid search: what fusing in keyword matching changed."""
    d = event.detail
    if event.component != "knowledge_base" or not event.ok or _detail_value(d, "mode") != "hybrid":
        return None
    moves = []
    lift, drop = _detail_value(d, "lift"), _detail_value(d, "drop")
    up, down = _detail_value(d, "bm25_up") or "0", _detail_value(d, "bm25_down") or "0"
    if lift:
        moves.append(
            _bm25_move(lift, "Raised")
            if up == "1"
            else f"Raised {up} (most: {_bm25_move(lift, '')})"
        )
    if drop:
        verb = "lowered" if lift else "Lowered"
        moves.append(
            _bm25_move(drop, verb)
            if down == "1"
            else f"{verb} {down} (most: {_bm25_move(drop, '')})"
        )
    return TraceStep("BM25 keyword match", " · ".join(moves) or "Kept the dense order")


def trace_steps(trace: list[TraceEvent], citations: list[Citation]) -> list[TraceStep]:
    """The live-trace boxes for one turn: each recorded step, then the reply it produced.

    A hybrid knowledge-base search shows as two boxes: the dense search, then what BM25
    changed in the order.
    """
    steps: list[TraceStep] = []
    for event in trace:
        steps.append(_describe(event))
        bm25 = _bm25_step(event)
        if bm25 is not None:
            steps.append(bm25)
    if not steps:
        return steps
    if not all(step.ok for step in steps):
        outcome = "Degraded: try again shortly"
    elif citations:
        outcome = f"Grounded answer · {len(citations)} source(s)"
    elif any(e.component == "knowledge_base" for e in trace):
        outcome = "Not in the knowledge base: ticket offered"
    else:
        outcome = "Sent to you"
    steps.append(TraceStep("Reply", outcome))
    return steps


def audit_rows(events: list[TraceEvent]) -> list[tuple[str, str, str, str]]:
    """Audit-log rows: (time, component, action, detail) for each backend call."""
    return [
        (
            f"{event.at:%H:%M:%S}",
            _AUDIT_NAMES.get(event.component, event.component),
            event.action if event.ok else f"{event.action}!",
            event.detail,
        )
        for event in events
    ]


def initials(email: str | None) -> str:
    """Avatar initials from an email: dana.lee@x -> DL, dana@x -> DA, unknown -> ?."""
    if not email:
        return "?"
    local = email.split("@", 1)[0]
    parts = [p for p in local.replace("_", ".").replace("-", ".").split(".") if p]
    if len(parts) >= 2:
        return (parts[0][0] + parts[1][0]).upper()
    return local[:2].upper() or "?"


def _time(moment: datetime) -> str:
    return f"{moment:%I:%M %p}".lstrip("0")


def header_html(
    now: datetime, route: str | None, turn_at: datetime | None, email: str | None
) -> str:
    """The top bar: brand and date, the current flow, and the session's employee."""
    pill = flow_label(route) if turn_at is None else f"{_time(turn_at)} · {flow_label(route)}"
    who = html.escape(email) if email else "Guest"
    role = "Employee · IT/HR help desk" if email else "Share your email to raise or check tickets"
    return (
        '<div class="sd-header">'
        f'<div><span class="sd-brand">NovaTech · SmartDesk</span>'
        f'<span class="sd-date">{now:%a, %b} {now.day} · {_time(now)}</span></div>'
        f'<div class="sd-pill">{html.escape(pill)}</div>'
        f'<div class="sd-user"><div class="sd-avatar">{html.escape(initials(email))}</div>'
        f'<div><div class="sd-name">{who}</div><div class="sd-role">{role}</div></div></div>'
        "</div>"
    )


def trace_html(steps: list[TraceStep]) -> str:
    """The Live trace card."""
    if not steps:
        body = '<div class="sd-empty">Send a message to see each step SmartDesk takes.</div>'
    else:
        rows = []
        for i, step in enumerate(steps):
            if i:
                rows.append('<div class="sd-link"></div>')
            box = (
                "sd-box" + (" sd-routing" if step.routing else "") + ("" if step.ok else " sd-fail")
            )
            rows.append(
                f'<div class="sd-step"><div class="{box}"><span class="sd-dot"></span>'
                f"{html.escape(step.name)}</div>"
                f'<div class="sd-detail">{html.escape(step.detail)}</div></div>'
            )
        body = "".join(rows)
    return f'<div class="sd-card"><div class="sd-label">Live trace</div>{body}</div>'


def audit_html(events: list[TraceEvent]) -> str:
    """The Audit log card: every backend call this session, oldest first."""
    rows = audit_rows(events)
    if not rows:
        body = '<div class="sd-audit-empty">No backend calls yet.</div>'
    else:
        body = "".join(
            f'<div class="sd-audit-row{"" if not action.endswith("!") else " sd-audit-fail"}">'
            f'<span class="sd-t">{t}</span><span>{html.escape(comp)}</span>'
            f"<span>{html.escape(action)}</span><span>{html.escape(detail)}</span></div>"
            for t, comp, action, detail in rows
        )
    return f'<div class="sd-audit"><div class="sd-label sd-label-dark">Audit log</div>{body}</div>'


_CSS = """
<style>
.stApp { background: #f3f2ee; color: #1d1d1b; }
header[data-testid="stHeader"] { background: transparent; }
.block-container { padding-top: 1.2rem; max-width: 1500px; }
.sd-header { display: flex; align-items: center; justify-content: space-between;
  background: #fbfaf7; border: 1px solid #e6e4de; border-radius: 14px; padding: 14px 24px;
  margin-bottom: 14px; box-shadow: inset 0 -3px 0 0 #e6e4de; }
.sd-brand { font-weight: 700; font-size: 1.3rem; color: #1d1d1b; margin-right: 12px; }
.sd-date { color: #8a8780; }
.sd-pill { background: #ecebe6; color: #1d1d1b; border-radius: 999px; padding: 6px 18px;
  font-weight: 500; }
.sd-user { display: flex; align-items: center; gap: 12px; }
.sd-avatar { width: 42px; height: 42px; border-radius: 50%; background: #1f8a63; color: #fff;
  display: flex; align-items: center; justify-content: center; font-weight: 600; }
.sd-name { font-weight: 600; color: #1d1d1b; }
.sd-role { color: #8a8780; font-size: .85rem; }
.sd-label { letter-spacing: .1em; font-size: .78rem; color: #8a8780; font-weight: 600;
  text-transform: uppercase; margin-bottom: 14px; }
.sd-card { background: #fff; border: 1px solid #e6e4de; border-radius: 14px; padding: 20px 24px;
  margin-bottom: 14px; }
.sd-step { display: flex; align-items: center; gap: 24px; }
.sd-box { flex: 0 0 300px; background: #effaf5; border: 1px solid #bfe3d2; border-radius: 10px;
  padding: 14px 18px; font-weight: 500; color: #1d1d1b; }
.sd-box.sd-routing { border-style: dashed; }
.sd-box.sd-fail { background: #fdf1ef; border-color: #eab6ad; }
.sd-dot { display: inline-block; width: 9px; height: 9px; border-radius: 50%;
  background: #1f8a63; margin-right: 12px; vertical-align: middle; }
.sd-fail .sd-dot { background: #c8553d; }
.sd-detail { color: #1f7a58; }
.sd-link { width: 1px; height: 16px; background: #cfcdc6; margin-left: 150px; }
.sd-empty { color: #8a8780; }
.sd-audit { background: #1d1d1b; border-radius: 14px; padding: 20px 24px; min-height: 220px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: .88rem; }
.sd-label-dark { color: #a3a199; font-family: inherit; }
.sd-audit-row { display: grid; grid-template-columns: 80px 80px 80px 1fr; gap: 12px;
  color: #c9eedd; padding: 3px 0; }
.sd-audit-row .sd-t { color: #7d7b75; }
.sd-audit-fail { color: #f0a493; }
.sd-audit-empty { color: #7d7b75; }
.st-key-chat_panel { background: #fff; border-radius: 14px; }
[data-testid="stAppDeployButton"] { display: none; }
.st-key-chat_panel [data-testid="stChatMessage"] { background: transparent; padding: 4px 0;
  display: flex; justify-content: flex-start; }
.st-key-chat_panel [data-testid^="stChatMessageAvatar"] { display: none; }
.st-key-chat_panel [data-testid="stChatMessageContent"] { background: #f1f0ec; color: #1d1d1b;
  border-radius: 10px; padding: 10px 16px; width: fit-content; max-width: 88%; flex: 0 1 auto;
  margin: 0; }
.st-key-chat_panel [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {
  justify-content: flex-end; }
.st-key-chat_panel [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"])
  [data-testid="stChatMessageContent"] { background: #1d1d1b; }
.st-key-chat_panel [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"])
  [data-testid="stChatMessageContent"] * { color: #fff; }
</style>
"""


# -- the Streamlit page --------------------------------------------------------------------


def run() -> None:
    """Render the Streamlit chat UI. Executes only under ``streamlit run`` (see module docs)."""
    import streamlit as st

    st.set_page_config(page_title="SmartDesk AI", page_icon="🛠️", layout="wide")
    st.html(_CSS)

    state = st.session_state
    if "session_id" not in state:
        state.session_id = None
    if "messages" not in state:
        # Each entry: {"role": "user"|"assistant", "text": str, "citations": [Citation, ...]}
        state.messages = [{"role": "assistant", "text": _GREETING, "citations": []}]
    state.setdefault("email", None)
    state.setdefault("route", None)
    state.setdefault("turn_at", None)
    state.setdefault("steps", [])
    state.setdefault("audit", [])

    # Placeholders filled at the end, so they reflect the turn processed on this run.
    header_slot = st.empty()
    left, right = st.columns([1, 1.05], gap="medium")
    with right:
        trace_slot = st.empty()
        audit_slot = st.empty()

    with left:
        chat = st.container(border=True, height=640, key="chat_panel")
        chat.html('<div class="sd-label">SmartDesk chat</div>')
        for turn in state.messages:
            with chat.chat_message(turn["role"]):
                st.markdown(as_markdown(turn["text"]))
                if turn["citations"]:
                    with st.expander("Sources"):
                        st.markdown(citations_markdown(turn["citations"]))

    prompt = st.chat_input("Ask a question, describe an issue, or check your tickets…")
    if prompt:
        state.messages.append({"role": "user", "text": prompt, "citations": []})
        with chat.chat_message("user"):
            st.markdown(prompt)
        with chat.chat_message("assistant"):
            working = st.empty()
            working.markdown("_Working…_")
            try:
                data = post_chat(api_url(), prompt, state.session_id)
            except httpx.HTTPError as exc:
                error = f"⚠️ I couldn't reach the backend ({exc}). Is `smartdesk serve` running?"
                working.markdown(error)
                state.messages.append({"role": "assistant", "text": error, "citations": []})
            else:
                state.session_id = data["session_id"]
                citations = [
                    Citation.model_validate(c)
                    for c in cast("list[object]", data.get("citations", []))
                ]
                trace = [
                    TraceEvent.model_validate(e)
                    for e in cast("list[object]", data.get("trace", []))
                ]
                reply = cast("str", data["reply"])
                working.markdown(as_markdown(reply))
                if citations:
                    with st.expander("Sources"):
                        st.markdown(citations_markdown(citations))
                state.messages.append({"role": "assistant", "text": reply, "citations": citations})
                state.email = cast("str | None", data.get("email"))
                state.route = cast("str | None", data.get("route"))
                state.turn_at = datetime.now()
                state.steps = trace_steps(trace, citations)
                state.audit = [*state.audit, *trace]

    header_slot.html(header_html(datetime.now(), state.route, state.turn_at, state.email))
    trace_slot.html(trace_html(state.steps))
    audit_slot.html(audit_html(state.audit))


if __name__ == "__main__":
    run()
