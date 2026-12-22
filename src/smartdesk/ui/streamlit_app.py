"""Streamlit chat client for SmartDesk AI (spec §3, T10).

A thin browser client over the FastAPI backend (:mod:`smartdesk.api.main`). It owns no agent
logic: it POSTs each message to ``/chat``, remembers the ``session_id`` the backend returns
so the whole session's memory (identity capture, human-in-the-loop confirmation, ticket
selection) is carried turn to turn, and renders the reply with a collapsible **Sources**
block when an answer is grounded in the knowledge base.

The page is laid out as a console: a header bar (current flow, the session's employee), the
chat on the left, and on the right a **Live trace** of the last turn (route, then each
backend call) and a running **Audit log** of every backend call this session — both built
from the backend's trace (see :mod:`smartdesk.agent.trace`). Each turn goes through
``/chat/stream``, so the live trace fills in step by step while the Agent works. A **Try
these** panel offers ready-made demo prompts (:mod:`smartdesk.ui.demo_prompts`), grouped by
what they show; clicking one switches the search mode if needed and sends it.

Run it with::

    uv run smartdesk serve &                 # the FastAPI backend (default :8000)
    uv run streamlit run src/smartdesk/ui/streamlit_app.py

Point it at a non-default backend with ``SMARTDESK_API_URL``. The pure helpers (citation,
trace and header rendering, :func:`post_chat`) are kept free of Streamlit so they are unit
-testable without a browser session; :func:`run` holds the UI and executes only under
``streamlit run``.
"""

import html
import json
import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from typing import cast

import httpx

from smartdesk.agent.trace import TraceEvent
from smartdesk.models import Citation
from smartdesk.ui.demo_prompts import DemoGroup, DemoPrompt, DemoPromptsError, load_demo_prompts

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


@dataclass(frozen=True)
class AuditTurn:
    """One turn in the audit log: when it ran, the Employee's message, and its backend calls.

    The message is the Employee's own text, shown only in their own browser; the backend
    trace itself never carries message text.
    """

    at: datetime
    message: str
    events: list[TraceEvent]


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


_log = logging.getLogger(__name__)


class StreamError(RuntimeError):
    """The backend's turn stream ended with an error, or without a reply."""


def post_chat_stream(
    base_url: str,
    message: str,
    session_id: str | None,
    on_event: Callable[[TraceEvent], None],
    *,
    search_mode: str | None = None,
    timeout: float = 60.0,
) -> dict[str, object]:
    """POST one turn to ``/chat/stream``: hand each trace event to ``on_event`` as it
    arrives, then return the final reply (the same fields as ``/chat``). ``search_mode``
    (dense, bm25, hybrid or compare) picks how this turn searches the knowledge base.

    Raises:
        httpx.HTTPError: on a transport failure or a non-2xx status.
        StreamError: if the stream reports an error or ends without a reply.
    """
    payload: dict[str, object] = {"message": message}
    if session_id is not None:
        payload["session_id"] = session_id
    if search_mode is not None:
        payload["search_mode"] = search_mode
    with httpx.stream("POST", f"{base_url}/chat/stream", json=payload, timeout=timeout) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if not line.strip():
                continue
            item = json.loads(line)
            kind = item.pop("type", None)
            if kind == "event":
                on_event(TraceEvent.model_validate(item["event"]))
            elif kind == "reply":
                result: dict[str, object] = item
                return result
            elif kind == "error":
                raise StreamError(str(item.get("detail", "The turn failed.")))
    raise StreamError("The backend ended the turn without a reply.")


_SESSION_RESTARTED = (
    "_Your earlier session had ended, so I started a new one. If you'd shared your email, "
    "please share it again._"
)


def send_turn(
    base_url: str,
    message: str,
    session_id: str | None,
    on_event: Callable[[TraceEvent], None],
    *,
    search_mode: str | None = None,
) -> tuple[dict[str, object], bool]:
    """Send one turn; if the backend no longer knows the session, start a new one and resend.

    The backend forgets every session when it restarts, and answers an old session id with
    404 before running anything, so resending the message without the id is safe. Returns
    the reply and whether a new session had to be started.

    Raises:
        httpx.HTTPError, StreamError: as :func:`post_chat_stream`, for any other failure.
    """
    try:
        reply = post_chat_stream(base_url, message, session_id, on_event, search_mode=search_mode)
        return reply, False
    except httpx.HTTPStatusError as exc:
        if session_id is None or exc.response.status_code != 404:
            raise
    reply = post_chat_stream(base_url, message, None, on_event, search_mode=search_mode)
    return reply, True


def friendly_error(exc: Exception) -> str:
    """What to tell the Employee when a turn fails: plain words, no URLs or status codes."""
    if isinstance(exc, httpx.TimeoutException):
        text = "SmartDesk is taking longer than usual to respond. Please try again in a moment."
    elif isinstance(exc, httpx.TransportError):
        text = (
            "I can't reach SmartDesk right now. Please try again in a minute; if it keeps "
            "happening, let your administrator know."
        )
    elif isinstance(exc, httpx.HTTPStatusError) and 400 <= exc.response.status_code < 500:
        if exc.response.status_code == 404:  # still unknown after starting a new session
            text = "Something went wrong on my side. Please try again."
        else:
            text = "I couldn't process that message. Please rephrase it and try again."
    else:
        text = "Something went wrong on my side while handling your message. Please try again."
    return f"⚠️ {text}"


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
        name = {
            "hybrid": "Knowledge base (dense)",
            "compare": "Knowledge base (dense)",
            "dense": "Knowledge base (dense only)",
            "bm25": "Knowledge base (BM25 only)",
        }.get(mode or "", "Knowledge base")
        routing = False
        hits, top = _detail_value(d, "hits"), _detail_value(d, "top")
        detail = f"{hits} passage(s) · top score {top}" if top else "No matching passages"
        if mode == "dense":
            detail += " · BM25 off"
        elif mode == "bm25":
            detail += " · dense off"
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
    mode = _detail_value(d, "mode")
    if event.component != "knowledge_base" or not event.ok or mode not in ("hybrid", "compare"):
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


def _compare_step(event: TraceEvent) -> TraceStep | None:
    """The box a compare search adds: dense alone's ranking beside the hybrid's."""
    d = event.detail
    dense_top, hybrid_top = _detail_value(d, "dense_top"), _detail_value(d, "hybrid_top")
    if event.component != "knowledge_base" or not event.ok or not dense_top or not hybrid_top:
        return None
    dense = [doc for doc in dense_top.split(",") if doc != "-"]
    hybrid = [doc for doc in hybrid_top.split(",") if doc != "-"]
    shared = len(set(dense) & set(hybrid))
    overlap = f"{shared} of {len(set(hybrid))} documents in both"
    if dense[:1] == hybrid[:1]:
        verdict = f"Same #1: {hybrid[0] if hybrid else 'none'}"
    else:
        verdict = f"#1 differs: dense {dense[0] if dense else 'none'} → hybrid {hybrid[0]}"
    return TraceStep(
        "Dense vs hybrid",
        f"{verdict} · {overlap}\n"
        f"Dense: {', '.join(dict.fromkeys(dense))}\n"
        f"Hybrid: {', '.join(dict.fromkeys(hybrid))}",
    )


def trace_steps(
    trace: list[TraceEvent], citations: list[Citation], *, final: bool = True
) -> list[TraceStep]:
    """The live-trace boxes for one turn: each recorded step, then the reply it produced.

    A hybrid knowledge-base search shows as two boxes: the dense search, then what BM25
    changed in the order; a compare search adds a third with both rankings side by side.
    While the turn is still running (``final=False``) there is no Reply box yet.
    """
    steps: list[TraceStep] = []
    for event in trace:
        steps.append(_describe(event))
        for extra in (_bm25_step(event), _compare_step(event)):
            if extra is not None:
                steps.append(extra)
    if not steps or not final:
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


_STEP_DELAY = 0.15  # seconds between live-trace steps appearing, for a new turn
_UNLOCK_DELAY = 0.8  # seconds to let the last step fade in before the page is redrawn
_MESSAGE_PREVIEW = 70  # characters of the Employee's message shown in an audit turn header


def _preview(text: str) -> str:
    """The Employee's message on one line, cut to ``_MESSAGE_PREVIEW`` characters."""
    text = " ".join(text.split())
    return text if len(text) <= _MESSAGE_PREVIEW else text[: _MESSAGE_PREVIEW - 1].rstrip() + "…"


def message_step(message: str) -> TraceStep:
    """The first live-trace block: the Employee's message, shown the moment it is sent."""
    return TraceStep("Your message", f"“{_preview(message)}”")


_LOADER = (
    '<div class="sd-loading"><span class="sd-dots"><i></i><i></i><i></i></span>'
    "Working on the next step…</div>"
)


def trace_html(
    steps: list[TraceStep], *, animate_from: int | None = None, pending: bool = False
) -> str:
    """The Live trace card.

    Steps from index ``animate_from`` on have just arrived and fade in one after another;
    earlier ones (already on screen) and a plain redraw (``None``) show at once. ``pending``
    means the turn is still running: with no steps yet it shows just the loader, otherwise a
    loader under the last completed step (never an empty box) for the one still running.
    """
    if pending and not steps:
        body = _LOADER
    elif not steps:
        body = '<div class="sd-empty">Send a message to see each step SmartDesk takes.</div>'
    else:
        rows = []
        for i, step in enumerate(steps):
            new = animate_from is not None and i >= animate_from
            cls = " sd-new" if new else ""
            delay = (
                f' style="animation-delay:{(i - (animate_from or 0)) * _STEP_DELAY:.2f}s"'
                if new
                else ""
            )
            if i:
                rows.append(f'<div class="sd-link{cls}"{delay}></div>')
            box = (
                "sd-box" + (" sd-routing" if step.routing else "") + ("" if step.ok else " sd-fail")
            )
            rows.append(
                f'<div class="sd-step{cls}"{delay}><div class="{box}"><span class="sd-dot"></span>'
                f"{html.escape(step.name)}</div>"
                f'<div class="sd-detail">{html.escape(step.detail)}</div></div>'
            )
        if pending:
            rows.append('<div class="sd-link sd-link-loading"></div>' + _LOADER)
        body = "".join(rows)
    return (
        '<div class="sd-card sd-trace"><div class="sd-label">Live trace</div>'
        f'<div class="sd-trace-scroll"><div>{body}</div></div></div>'
    )


def _detail_html(detail: str) -> str:
    """Call details with each ``key=`` dimmed, so the values stand out."""
    parts = []
    for token in detail.split():
        key, sep, value = token.partition("=")
        if sep:
            parts.append(f'<span class="sd-k">{html.escape(key)}=</span>{html.escape(value)}')
        else:
            parts.append(html.escape(token))
    return " ".join(parts)


def audit_html(turns: list[AuditTurn], *, animate: bool = False) -> str:
    """The Audit log card: every backend call this session, grouped by turn, newest first.

    The list scrolls inside the card; the newest turn is on top (and highlighted), so it is
    always in view without scrolling.
    """
    calls = sum(len(turn.events) for turn in turns)
    head = (
        '<div class="sd-audit-head"><span class="sd-label sd-label-dark">Audit log</span>'
        f'<span class="sd-audit-count">{calls} calls · newest first</span></div>'
        if calls
        else '<div class="sd-label sd-label-dark">Audit log</div>'
    )
    if not calls:
        empty = '<div class="sd-audit-empty">No backend calls yet.</div>'
        return f'<div class="sd-audit">{head}{empty}</div>'
    blocks = []
    for i, turn in enumerate(reversed(turns)):
        message = _preview(turn.message)
        rows = "".join(
            f'<div class="sd-audit-row{" sd-audit-fail" if action.endswith("!") else ""}">'
            f'<span class="sd-t">{t}</span>'
            f'<span class="sd-c sd-c-{html.escape(comp)}">{html.escape(comp)}</span>'
            f"<span>{html.escape(action)}</span><span>{_detail_html(detail)}</span></div>"
            for t, comp, action, detail in audit_rows(turn.events)
        )
        latest = " sd-latest" + (" sd-fresh" if animate else "") if i == 0 else ""
        blocks.append(
            f'<div class="sd-audit-turn{latest}">'
            f'<div class="sd-audit-turnhead">{turn.at:%H:%M:%S} · “{html.escape(message)}”</div>'
            f"{rows}</div>"
        )
    return f'<div class="sd-audit">{head}<div class="sd-audit-scroll">{"".join(blocks)}</div></div>'


_CSS = """
<style>
.stApp { background: #f3f2ee; color: #1d1d1b; }
header[data-testid="stHeader"] { background: transparent; }
/* Fit the window: the header, the toolbar and the chat input take a fixed height and both
   columns share what is left (--sd-panel-h), so only the panels scroll, never the page. */
:root { --sd-panel-h: max(320px, calc(100vh - 228px)); }
.block-container { padding-top: .6rem; padding-bottom: 0; max-width: 1500px; }
[data-testid="stBottomBlockContainer"] { padding-top: .5rem; padding-bottom: .9rem;
  max-width: 1500px; }
.sd-header { display: flex; align-items: center; justify-content: space-between;
  background: #fbfaf7; border: 1px solid #e6e4de; border-radius: 14px; padding: 8px 20px;
  box-shadow: inset 0 -3px 0 0 #e6e4de; }
.sd-brand { font-weight: 700; font-size: 1.15rem; color: #1d1d1b; margin-right: 12px; }
.sd-date { color: #8a8780; }
.sd-pill { background: #ecebe6; color: #1d1d1b; border-radius: 999px; padding: 4px 16px;
  font-weight: 500; }
.sd-user { display: flex; align-items: center; gap: 12px; }
.sd-avatar { width: 36px; height: 36px; border-radius: 50%; background: #1f8a63; color: #fff;
  display: flex; align-items: center; justify-content: center; font-weight: 600; }
.sd-name { font-weight: 600; color: #1d1d1b; }
.sd-role { color: #8a8780; font-size: .85rem; }
.sd-label { letter-spacing: .1em; font-size: .78rem; color: #8a8780; font-weight: 600;
  text-transform: uppercase; margin-bottom: 10px; }
.sd-card { background: #fff; border: 1px solid #e6e4de; border-radius: 14px; padding: 14px 20px; }
/* trace: scrolls inside the card, anchored to the newest step (column-reverse) */
.sd-trace { display: flex; flex-direction: column; box-sizing: border-box;
  max-height: calc(var(--sd-panel-h) * .62); }
.sd-trace-scroll { flex: 1 1 auto; min-height: 0; overflow-y: auto; display: flex;
  flex-direction: column-reverse; scrollbar-width: thin; }
.sd-trace-scroll > div { margin-bottom: auto; }  /* top-aligned when it fits */
.sd-step { display: flex; align-items: center; gap: 18px; }
.sd-box { flex: 0 0 210px; background: #effaf5; border: 1px solid #bfe3d2; border-radius: 9px;
  padding: 6px 14px; font-weight: 500; color: #1d1d1b; font-size: .93rem; }
.sd-box.sd-routing { border-style: dashed; }
.sd-box.sd-fail { background: #fdf1ef; border-color: #eab6ad; }
.sd-dot { display: inline-block; width: 9px; height: 9px; border-radius: 50%;
  background: #1f8a63; margin-right: 12px; vertical-align: middle; }
.sd-fail .sd-dot { background: #c8553d; }
.sd-detail { color: #1f7a58; white-space: pre-line; font-size: .93rem; line-height: 1.35; }
.sd-link { width: 1px; height: 8px; background: #cfcdc6; margin-left: 105px; }
.sd-empty { color: #8a8780; }
/* live trace: steps arrive one after another for a new turn */
@keyframes sd-fade-up { from { opacity: 0; transform: translateY(8px); }
  to { opacity: 1; transform: none; } }
@keyframes sd-grow { from { transform: scaleY(0); } to { transform: scaleY(1); } }
.sd-step.sd-new { opacity: 0; animation: sd-fade-up .4s ease-out forwards; }
.sd-link.sd-new { transform: scaleY(0); transform-origin: top;
  animation: sd-grow .25s ease-out forwards; }
@keyframes sd-bounce { 0%, 80%, 100% { opacity: .25; transform: translateY(0); }
  40% { opacity: 1; transform: translateY(-3px); } }
.sd-loading { display: flex; align-items: center; gap: 10px; color: #8a8780;
  padding: 6px 14px; animation: sd-fade-up .3s ease-out; }
.sd-dots { display: inline-flex; gap: 4px; }
.sd-dots i { width: 6px; height: 6px; border-radius: 50%; background: #1f8a63;
  animation: sd-bounce 1.2s ease-in-out infinite; }
.sd-dots i:nth-child(2) { animation-delay: .15s; }
.sd-dots i:nth-child(3) { animation-delay: .3s; }
.sd-link-loading { background: repeating-linear-gradient(#cfcdc6 0 3px, transparent 3px 6px); }
.sd-box { transition: box-shadow .2s ease, transform .2s ease; }
.sd-box:hover { box-shadow: 0 2px 10px rgba(31, 138, 99, .15); transform: translateX(2px); }
/* audit log: scrolls inside the card, newest turn first */
.sd-audit { background: #1d1d1b; border-radius: 14px; padding: 14px 20px; height: 100%;
  box-sizing: border-box; display: flex; flex-direction: column;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: .82rem; }
.sd-label-dark { color: #a3a199; font-family: inherit; margin-bottom: 0; }
.sd-audit-head { display: flex; justify-content: space-between; align-items: baseline;
  margin-bottom: 8px; }
.sd-audit-count { color: #7d7b75; font-size: .78rem; }
.sd-audit-scroll { flex: 1 1 auto; min-height: 0; overflow-y: auto; padding-right: 8px;
  scrollbar-width: thin; scrollbar-color: #4a4944 transparent; }
.sd-audit-scroll::-webkit-scrollbar { width: 6px; }
.sd-audit-scroll::-webkit-scrollbar-thumb { background: #4a4944; border-radius: 3px; }
.sd-audit-turn { border-left: 2px solid #3a3935; padding: 4px 0 8px 12px; margin-bottom: 10px;
  opacity: .55; transition: opacity .2s ease; }
.sd-audit-turn:hover { opacity: .9; }
.sd-audit-turn.sd-latest { border-left-color: #1f8a63; opacity: 1; }
.sd-audit-turn.sd-fresh { animation: sd-fade-up .4s ease-out; }
.sd-audit-turnhead { color: #a3a199; font-family: "Source Sans Pro", sans-serif;
  font-size: .82rem; margin-bottom: 4px; white-space: nowrap; overflow: hidden;
  text-overflow: ellipsis; }
.sd-audit-row { display: grid; grid-template-columns: 70px 74px 72px 1fr; gap: 10px;
  color: #c9eedd; padding: 2px 0; align-items: baseline; }
.sd-audit-row > span:last-child { word-break: break-word; }
.sd-audit-row .sd-t { color: #7d7b75; }
.sd-k { color: #7d7b75; }
.sd-c { border-radius: 4px; padding: 0 6px; font-size: .78rem; text-align: center;
  width: fit-content; }
.sd-c-router { background: #2f3a35; color: #a8d5c2; }
.sd-c-model { background: #35304a; color: #c6bdf0; }
.sd-c-kb { background: #3a3424; color: #e8d39a; }
.sd-c-tickets { background: #24343f; color: #a3cde8; }
.sd-audit-fail, .sd-audit-fail .sd-k { color: #f0a493; }
.sd-audit-empty { color: #7d7b75; }
@media (prefers-reduced-motion: reduce) {
  .sd-step.sd-new, .sd-link.sd-new, .sd-audit-turn.sd-fresh {
    animation: none; opacity: 1; transform: none; }
  .sd-loading, .sd-dots i { animation: none; }
  .sd-dots i { opacity: .7; }
}
.st-key-chat_panel { background: #fff; border-radius: 14px; }
/* Streamlit sizes a container through the wrapper around it, so the height goes there. */
[data-testid="stLayoutWrapper"]:has(> .st-key-chat_panel),
[data-testid="stLayoutWrapper"]:has(> .st-key-side_panel) {
  height: var(--sd-panel-h) !important; flex: 0 0 var(--sd-panel-h) !important; }
/* right column: the trace takes the height it needs (up to 60%), the audit log the rest */
.st-key-side_panel { flex-wrap: nowrap; }
.st-key-side_panel > div:first-child { flex: 0 0 auto; }
.st-key-side_panel > div:last-child { flex: 1 1 0; min-height: 110px; }
.st-key-side_panel > div:last-child [data-testid="stHtml"],
.st-key-side_panel > div:last-child [data-testid="stHtml"] > div { height: 100%; }
/* toolbar row under the header */
.st-key-toolbar { align-items: center; gap: 14px; }
.st-key-toolbar [data-testid="stCaptionContainer"] { margin: 0; }
.sd-toolbar-label { color: #8a8780; font-size: .85rem; white-space: nowrap; }
/* "Try these" panel: wide enough for a prompt and its note on two lines */
[data-testid="stPopoverBody"]:has(.st-key-demo_panel) { width: min(620px, 90vw); }
.st-key-demo_panel [data-testid="stButton"] button,
.st-key-demo_panel [data-testid="stButton"] button * { justify-content: flex-start;
  text-align: left; }
.st-key-demo_panel [data-testid="stCaptionContainer"] { margin-top: -6px; }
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


# The knowledge-base search modes the console offers, with a one-line explanation each.
_SEARCH_MODES = {
    "dense": ("Dense", "Meaning only: finds passages that say the same thing in other words."),
    "bm25": ("BM25", "Keywords only: finds passages that use the same words."),
    "hybrid": ("Hybrid", "Both, fused (the default): meaning and keywords together."),
    "compare": ("Compare", "Answers with hybrid, and shows dense alone's ranking beside it."),
}


def demo_caption(prompt: DemoPrompt) -> str:
    """The line under a demo prompt in the panel: the mode it switches to, then what to expect."""
    mode = f"Switches to {_SEARCH_MODES[prompt.mode][0]}" if prompt.mode else "Any mode"
    return f"**{mode}** · {prompt.note}"


def demo_toast(prompt: DemoPrompt) -> str:
    """The note shown when a demo prompt is sent."""
    if prompt.mode:
        return f"Sent with {_SEARCH_MODES[prompt.mode][0]} search. {prompt.note}"
    return f"Sent. {prompt.note}"


@cache
def _demo_groups() -> list[DemoGroup]:
    """The demo prompts, read once; none (so no panel) if the file is missing or malformed."""
    try:
        return load_demo_prompts()
    except DemoPromptsError as exc:
        _log.warning("No demo prompts: %s", exc)
        return []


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
    state.setdefault("audit", [])  # list[AuditTurn]

    def queue_demo(prompt: DemoPrompt) -> None:
        """A demo prompt was clicked: switch the search mode, and send it on this rerun."""
        if prompt.mode:
            state.search_mode = prompt.mode
        state.queued_demo = prompt
        # A popover under a new key starts closed: the panel shuts so the reply is in view.
        state.demo_round = state.get("demo_round", 0) + 1

    def draw_toolbar(busy: bool) -> str:
        """The demo prompts and the search-mode switch; returns the chosen mode. ``busy``
        (a message is being sent this run) locks both, since changing either reruns the page
        and would cut the streaming reply off."""
        if groups := _demo_groups():
            with (
                st.popover(
                    "Try these",
                    icon=":material/lightbulb:",
                    key=f"demo_popover_{state.get('demo_round', 0)}",
                    disabled=busy,
                ),
                st.container(height=460, key="demo_panel", gap="small"),
            ):
                for g, group in enumerate(groups):
                    st.markdown(f"**{group.title}**")
                    st.caption(group.blurb)
                    for i, demo in enumerate(group.prompts):
                        st.button(
                            demo.text,
                            key=f"demo-{g}-{i}",
                            on_click=queue_demo,
                            args=(demo,),
                            width="stretch",
                        )
                        st.caption(demo_caption(demo))
        st.html('<span class="sd-toolbar-label">Knowledge-base search</span>', width="content")
        chosen = st.segmented_control(
            "Knowledge-base search",
            options=list(_SEARCH_MODES),
            format_func=lambda mode: _SEARCH_MODES[mode][0],
            default="hybrid",
            key="search_mode",
            label_visibility="collapsed",
            disabled=busy,
        )
        mode = chosen or "hybrid"  # clicking the selected option clears it
        st.caption(_SEARCH_MODES[mode][1])
        return mode

    header_slot = st.empty()
    # Drawn further down, once we know whether a message is being sent this run.
    toolbar = st.container(horizontal=True, vertical_alignment="center", key="toolbar")
    left, right = st.columns([1, 1.05], gap="medium")
    with right, st.container(key="side_panel", gap="small"):
        trace_slot = st.empty()
        audit_slot = st.empty()

    def render(*, animate_from: int | None = None, pending: bool = False) -> None:
        header_slot.html(header_html(datetime.now(), state.route, state.turn_at, state.email))
        trace_slot.html(trace_html(state.steps, animate_from=animate_from, pending=pending))
        audit_slot.html(audit_html(state.audit, animate=animate_from is not None))

    render()  # current state at once, so nothing looks stale while a turn is processed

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
    queued = state.pop("queued_demo", None)
    if not prompt and queued is not None:
        prompt = queued.text
        st.toast(demo_toast(queued), icon=":material/lightbulb:")
    with toolbar:
        search_mode = draw_toolbar(busy=bool(prompt))
    if prompt:
        state.messages.append({"role": "user", "text": prompt, "citations": []})
        with chat.chat_message("user"):
            st.markdown(prompt)
        sent_at = datetime.now()  # the audit turn is stamped with when the message was sent
        live: list[TraceEvent] = []
        first = message_step(prompt)
        trace_slot.html(trace_html([first], animate_from=0, pending=True))
        shown = 1  # live-trace steps already on screen this turn

        def on_event(event: TraceEvent) -> None:
            """Show each step the moment the backend records it; only the new one fades in."""
            nonlocal shown
            live.append(event)
            steps = [first, *trace_steps(live, [], final=False)]
            trace_slot.html(trace_html(steps, animate_from=shown, pending=True))
            shown = len(steps)

        with chat.chat_message("assistant"):
            working = st.empty()
            working.markdown("_Working…_")
            try:
                data, restarted = send_turn(
                    api_url(), prompt, state.session_id, on_event, search_mode=search_mode
                )
            except (httpx.HTTPError, StreamError) as exc:
                _log.warning("SmartDesk turn failed: %r", exc)  # details for the operator
                error = friendly_error(exc)
                working.markdown(error)
                state.messages.append({"role": "assistant", "text": error, "citations": []})
                state.steps = [
                    first,
                    *trace_steps(live, [], final=False),
                    TraceStep("Reply", "Didn't finish: see the message in the chat", ok=False),
                ]
                render(animate_from=shown)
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
                if restarted:
                    reply = f"{reply}\n\n{_SESSION_RESTARTED}"
                working.markdown(as_markdown(reply))
                if citations:
                    with st.expander("Sources"):
                        st.markdown(citations_markdown(citations))
                state.messages.append({"role": "assistant", "text": reply, "citations": citations})
                state.email = cast("str | None", data.get("email"))
                state.route = cast("str | None", data.get("route"))
                state.turn_at = datetime.now()
                state.steps = [first, *trace_steps(trace, citations)]
                if trace:
                    state.audit = [*state.audit, AuditTurn(sent_at, prompt, trace)]
                render(animate_from=shown)  # the steps already shown stay; the Reply fades in
        # Redraw once the turn is over, so the toolbar locked for it unlocks again.
        time.sleep(_UNLOCK_DELAY)
        st.rerun()


if __name__ == "__main__":
    run()
