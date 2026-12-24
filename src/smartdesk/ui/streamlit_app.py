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
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from typing import Any, Literal, cast

import httpx
from pydantic import ValidationError

from smartdesk.agent.trace import TraceEvent
from smartdesk.models import Category, Citation, Priority, Ticket, TicketDraft
from smartdesk.ui.demo_prompts import (
    CheckedMode,
    DemoGroup,
    DemoPrompt,
    DemoPromptsError,
    load_demo_prompts,
)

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
    "confirm  via=form": "Ticket form submitted: your click is the confirmation",
    "view  via=form": "Opens the ticket you picked, with its live status",
    "comment  via=form": "Posts your comment: your click is the confirmation",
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
    "cache": "cache",
}


@dataclass(frozen=True)
class RankRow:
    """One row of the dense-vs-hybrid table: a rank, the document each search put there,
    and how the hybrid's document moved compared with dense alone."""

    rank: int
    dense: str  # "" when dense found fewer documents
    hybrid: str
    change: str  # "same", "up 2", "down 3", "new" (not in dense's list) or ""
    dense_kept: bool = True  # False: dense's document isn't in the hybrid's list at all


@dataclass(frozen=True)
class TraceStep:
    """One box in the live trace: a name, what happened there, and how to draw it."""

    name: str
    detail: str
    ok: bool = True
    routing: bool = False  # drawn dashed, like a gateway: it decides, it doesn't fetch
    ranking: tuple[RankRow, ...] = ()  # a side-by-side table under the detail (compare)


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


def parse_event(raw: object) -> TraceEvent | None:
    """A trace event from the backend, or None if this console doesn't know its kind.

    The backend can be newer than the console (a new step type, say); an unknown step is
    left out of the trace rather than failing the whole turn.
    """
    try:
        return TraceEvent.model_validate(raw)
    except ValidationError:
        _log.warning("Skipping a trace event this console doesn't recognise: %r", raw)
        return None


def post_chat_stream(
    base_url: str,
    message: str,
    session_id: str | None,
    on_event: Callable[[TraceEvent], None],
    *,
    search_mode: str | None = None,
    outage: str | None = None,
    openai_timeout: float | None = None,
    timeout: float = 60.0,
) -> dict[str, object]:
    """POST one turn to ``/chat/stream``: hand each trace event to ``on_event`` as it
    arrives, then return the final reply (the same fields as ``/chat``). ``search_mode``
    (dense, bm25, hybrid or compare) picks how this turn searches the knowledge base;
    ``openai_timeout`` replaces the server's OpenAI timeout for this turn (a drill).

    Raises:
        httpx.HTTPError: on a transport failure or a non-2xx status.
        StreamError: if the stream reports an error or ends without a reply.
    """
    payload: dict[str, object] = {"message": message}
    if session_id is not None:
        payload["session_id"] = session_id
    if search_mode is not None:
        payload["search_mode"] = search_mode
    if outage is not None:
        payload["simulate_outage"] = outage
    if openai_timeout is not None:
        payload["openai_timeout"] = openai_timeout
    with httpx.stream("POST", f"{base_url}/chat/stream", json=payload, timeout=timeout) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if not line.strip():
                continue
            item = json.loads(line)
            kind = item.pop("type", None)
            if kind == "event":
                event = parse_event(item["event"])
                if event is not None:
                    on_event(event)
            elif kind == "reply":
                result: dict[str, object] = item
                return result
            elif kind == "error":
                raise StreamError(str(item.get("detail", "The turn failed.")))
    raise StreamError("The backend ended the turn without a reply.")


_CACHE_SKIPPED = {
    "email": "Not used: messages with an email address are never shared",
}


def cache_note(trace: list[TraceEvent]) -> str | None:
    """A line under a reply that came from the answer cache, so it's visible in the chat."""
    for event in trace:
        if event.component == "cache" and event.action == "hit":
            stored = _detail_value(event.detail, "stored") or "earlier"
            if _detail_value(event.detail, "mode") == "compare":
                return (
                    f"_⚡ Answer from the cache (saved at {stored}): no model call. "
                    "The dense-vs-hybrid table in the trace is from a fresh search._"
                )
            return f"_⚡ From the answer cache (saved at {stored}): no search, no model call._"
    return None


# Why the backend no longer knew this browser's session (its ``X-Session-Ended`` header), and
# what to tell the Employee once a new session has been started.
_SESSION_ENDED_HEADER = "X-Session-Ended"
_SESSION_RESTARTED = {
    "expired": "_Your earlier session had expired after being idle, so I started a new one. "
    "If you'd shared your email, please share it again._",
    "evicted": "_Your earlier session was closed to make room for others, so I started a new "
    "one. If you'd shared your email, please share it again._",
    "unknown": "_Your earlier session had ended, so I started a new one. If you'd shared your "
    "email, please share it again._",
}
_SESSION_TRACE = {
    "expired": "Earlier session expired (idle past the time-to-live): started a new one",
    "evicted": "Earlier session closed (session limit reached): started a new one",
    "unknown": "Earlier session unknown (backend restarted): started a new one",
}


def session_end_reason(exc: httpx.HTTPStatusError) -> str:
    """Why the backend answered 404 for a session id: expired, evicted or unknown."""
    reason = exc.response.headers.get(_SESSION_ENDED_HEADER, "unknown")
    return reason if reason in _SESSION_RESTARTED else "unknown"


def send_turn(
    base_url: str,
    message: str,
    session_id: str | None,
    on_event: Callable[[TraceEvent], None],
    *,
    search_mode: str | None = None,
    outage: str | None = None,
    openai_timeout: float | None = None,
) -> tuple[dict[str, object], str | None]:
    """Send one turn; if the backend no longer knows the session, start a new one and resend.

    The backend forgets a session when it expires, is evicted under the session cap, or the
    backend restarts, and answers the old id with 404 before running anything, so resending
    the message without the id is safe. Returns the reply and, if a new session had to be
    started, why the old one ended (``expired``, ``evicted`` or ``unknown``).

    Raises:
        httpx.HTTPError, StreamError: as :func:`post_chat_stream`, for any other failure.
    """
    drills: dict[str, Any] = {
        "search_mode": search_mode,
        "outage": outage,
        "openai_timeout": openai_timeout,
    }
    try:
        reply = post_chat_stream(base_url, message, session_id, on_event, **drills)
        return reply, None
    except httpx.HTTPStatusError as exc:
        if session_id is None or exc.response.status_code != 404:
            raise
        ended = session_end_reason(exc)
    reply = post_chat_stream(base_url, message, None, on_event, **drills)
    return reply, ended


DRAFT_INTRO = (
    "Here's the support ticket I'll raise for you. Check the details below and change "
    "anything that isn't right: nothing is created until you press **Create ticket**."
)
_NOT_SET = "Not set"


@dataclass(frozen=True)
class TicketForm:
    """A drafted ticket awaiting confirmation, as the chat's form shows it."""

    draft: TicketDraft
    reasons: dict[str, str]
    round: int  # a new number per draft, so the form's fields start from the new values


def ticket_form_from(data: dict[str, object], round_: int) -> TicketForm | None:
    """The form to show after a reply, or None if no ticket awaits confirmation."""
    raw = data.get("ticket_draft")
    if raw is None:
        return None
    reasons = cast("dict[str, str]", data.get("draft_reasons") or {})
    return TicketForm(TicketDraft.model_validate(raw), dict(reasons), round_)


def suggestion_caption(field: str, value: str | None, reasons: dict[str, str]) -> str:
    """The note under an inferred field: what SmartDesk suggested and why."""
    if value is None:
        return "Not inferred: choose one if you know it."
    reason = reasons.get(field)
    return f"Suggested {value}" + (f": {reason}" if reason else "")


def form_fields(summary: str, description: str, category: str, priority: str) -> dict[str, object]:
    """The submitted form as ``/chat/ticket`` fields ("Not set" sends no value)."""
    return {
        "summary": summary.strip(),
        "description": description.strip(),
        "category": None if category == _NOT_SET else category,
        "priority": None if priority == _NOT_SET else priority,
    }


def post_ticket_form(
    base_url: str,
    session_id: str,
    action: str,
    fields: dict[str, object] | None,
    *,
    outage: str | None = None,
    timeout: float = 60.0,
) -> dict[str, object]:
    """Submit the ticket form: create the drafted ticket with ``fields``, or cancel it.

    Raises:
        httpx.HTTPError: on a transport failure or a non-2xx status (409: no draft waiting).
    """
    payload = {
        "session_id": session_id,
        "action": action,
        "fields": fields,
        "simulate_outage": outage,
    }
    response = httpx.post(f"{base_url}/chat/ticket", json=payload, timeout=timeout)
    response.raise_for_status()
    result: dict[str, object] = response.json()
    return result


def post_ticket_action(
    base_url: str, action: str, payload: dict[str, object], *, timeout: float = 60.0
) -> dict[str, object]:
    """Open (``view``) or comment on (``comment``) one of the session's tickets.

    Raises:
        httpx.HTTPError: on a transport failure or a non-2xx status.
    """
    response = httpx.post(f"{base_url}/chat/ticket/{action}", json=payload, timeout=timeout)
    response.raise_for_status()
    result: dict[str, object] = response.json()
    return result


def post_clear_cache(base_url: str, *, timeout: float = 15.0) -> int:
    """Empty the backend's shared answer cache; returns how many answers it held.

    Raises:
        httpx.HTTPError: on a transport failure or a non-2xx status.
    """
    response = httpx.post(f"{base_url}/cache/clear", timeout=timeout)
    response.raise_for_status()
    return int(response.json().get("cleared", 0))


def get_session_stats(base_url: str, *, timeout: float = 5.0) -> dict[str, int]:
    """The backend's session limits and counts (``GET /sessions``).

    Raises:
        httpx.HTTPError: on a transport failure or a non-2xx status.
    """
    response = httpx.get(f"{base_url}/sessions", timeout=timeout)
    response.raise_for_status()
    stats: dict[str, int] = response.json()
    return stats


def post_session_limits(
    base_url: str, ttl_seconds: int, max_sessions: int, *, timeout: float = 5.0
) -> dict[str, int]:
    """Change the backend's session limits while it runs; returns the new stats.

    Raises:
        httpx.HTTPError: on a transport failure or a non-2xx status.
    """
    response = httpx.post(
        f"{base_url}/sessions/limits",
        json={"ttl_seconds": ttl_seconds, "max_sessions": max_sessions},
        timeout=timeout,
    )
    response.raise_for_status()
    stats: dict[str, int] = response.json()
    return stats


def duration_text(seconds: int) -> str:
    """A time-to-live in plain words: "never", "45 s", "2 min", "1 h 30 min"."""
    if seconds <= 0:
        return "never"
    if seconds < 60:
        return f"{seconds} s"
    minutes, secs = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    parts = ([f"{hours} h"] if hours else []) + ([f"{minutes} min"] if minutes else [])
    parts += [f"{secs} s"] if secs else []
    return " ".join(parts)


def session_stats_text(stats: dict[str, int]) -> str:
    """One line for the drills panel: what is live and what has ended since the start."""
    return (
        f"**{stats['active']}** of {stats['max_sessions']} sessions live · idle expiry "
        f"{duration_text(stats['ttl_seconds'])} · {stats['expired']} expired, "
        f"{stats['evicted']} closed for room since the backend started"
    )


# The outage drills the console offers: (label, what the audience will see).
OUTAGES: dict[str, tuple[str, str]] = {
    "off": ("Off", "Everything runs normally."),
    "assistant": (
        "Assistant model (every model call)",
        'Every message gets a polite "try again shortly". Nothing is lost: send it again '
        "once the drill is off.",
    ),
    "answer": (
        "Answer model only",
        "Routing and search still work. New questions get the polite reply, but questions "
        "already in the answer cache are still answered.",
    ),
    "drafter": (
        "Ticket drafter",
        "Tickets are still drafted, from the plain fallback: your own words, no category or "
        "priority suggestion.",
    ),
    "ticketing": (
        "Jira",
        "Creating a ticket, status and comments fail politely. The ticket form keeps your "
        "edits, so Create works once Jira is back.",
    ),
    "assistant_slow": (
        "Assistant model hangs (real timeouts)",
        "Model calls really go out, to an address that never answers. Each waits out the "
        "timeout below and is retried; the trace shows every attempt. At the 15 s default the "
        "polite reply comes after about 46 s.",
    ),
}

# The timeout drill: 0 keeps the server's OPENAI_TIMEOUT_SECONDS. The ceiling keeps one
# hung attempt inside the console's 60 s wait for the next streamed line.
OPENAI_TIMEOUT_MAX = 45


def outage_choice(value: str | None) -> str | None:
    """The drill to send with requests: None when the switch is off."""
    return None if value in (None, "off") else value


def timeout_choice(value: float | None) -> float | None:
    """The OpenAI timeout to send with a turn: None (the server's own) for 0 or unset."""
    return float(value) if value else None


def ticket_from(data: dict[str, object]) -> Ticket | None:
    """The ticket a reply opened (for the ticket card), if any."""
    raw = data.get("ticket_view")
    return None if raw is None else Ticket.model_validate(raw)


def choices_from(data: dict[str, object]) -> list[Ticket]:
    """The tickets a reply listed to choose from."""
    return [Ticket.model_validate(t) for t in cast("list[object]", data.get("ticket_choices", []))]


TICKET_INTRO = (
    "Here's your ticket. Its live status and updates are below, and you can add a comment there."
)


def widget_intro(data: dict[str, object], reply: str) -> str:
    """The chat text above a form, card or list (which shows the details itself)."""
    if data.get("ticket_draft") is not None:
        return DRAFT_INTRO
    if data.get("ticket_view") is not None:
        return reply if reply.startswith("Sent") else TICKET_INTRO
    choices = data.get("ticket_choices") or []
    if choices:
        return (
            f"You have {len(cast('list[object]', choices))} tickets. Open one below, "
            "or reply with its number."
        )
    return reply


_STATUS_CLASS = {
    "Open": "open",
    "In Progress": "progress",
    "Resolved": "resolved",
    "Closed": "closed",
}


def _status_pill(ticket: Ticket) -> str:
    kind = _STATUS_CLASS.get(ticket.status.value, "open")
    return f'<span class="sd-st sd-st-{kind}">{html.escape(ticket.status.value)}</span>'


def ticket_row_html(ticket: Ticket) -> str:
    """One line of the ticket list: id, status and summary."""
    return (
        f'<div class="sd-trow"><b>{html.escape(ticket.id)}</b> {_status_pill(ticket)} '
        f"<span>{html.escape(ticket.summary)}</span></div>"
    )


def ticket_card_html(ticket: Ticket) -> str:
    """The ticket card: id, status, summary, category, priority, link and the updates."""
    facts = [
        f"<span><i>Category</i> {html.escape(ticket.category.value)}</span>"
        if ticket.category
        else "",
        f"<span><i>Priority</i> {html.escape(ticket.priority.value)}</span>"
        if ticket.priority
        else "",
        f'<a href="{html.escape(ticket.url)}" target="_blank">Open in Jira ↗</a>'
        if ticket.url
        else "",
    ]
    updates = []
    for comment in ticket.comments:
        mine = comment.startswith("Reply from ")
        who, _, body = comment.partition(": ") if mine else ("Support team", "", comment)
        who = "You" if mine else who
        cls = "sd-upd sd-upd-me" if mine else "sd-upd"
        updates.append(
            f'<div class="{cls}"><b>{html.escape(who)}</b> {html.escape(body or comment)}</div>'
        )
    body = "".join(updates) or '<div class="sd-upd sd-upd-none">No updates yet.</div>'
    return (
        '<div class="sd-tcard">'
        f'<div class="sd-tcard-head"><b>{html.escape(ticket.id)}</b>{_status_pill(ticket)}</div>'
        f'<div class="sd-tcard-sum">{html.escape(ticket.summary)}</div>'
        f'<div class="sd-tcard-facts">{"".join(f for f in facts if f)}</div>'
        f'<div class="sd-tcard-label">Updates</div>{body}</div>'
    )


_WIDGET_KINDS_LIVE = ("form", "card", "list")
_TICKET_ID_RE = re.compile(r"\b[A-Z][A-Z0-9]*-\d+\b")


def widget_from(data: dict[str, object], key: int) -> dict[str, Any] | None:
    """The form, card or list a reply carries, to anchor under its chat line."""
    form = ticket_form_from(data, key)
    if form is not None:
        return {"kind": "form", "key": key, "form": form}
    ticket = ticket_from(data)
    if ticket is not None:
        return {"kind": "card", "key": key, "ticket": ticket}
    choices = choices_from(data)
    if choices:
        return {"kind": "list", "key": key, "tickets": choices}
    return None


def active_widget_index(messages: list[dict[str, Any]]) -> int | None:
    """The message whose widget is interactive: the newest one with a form, card or list."""
    for i in range(len(messages) - 1, -1, -1):
        widget = messages[i].get("widget")
        if widget is not None and widget["kind"] in _WIDGET_KINDS_LIVE:
            return i
    return None


def submitted_widget(
    form: TicketForm, fields: dict[str, object], action: str, data: dict[str, object]
) -> dict[str, Any]:
    """What a submitted ticket form collapses to: what was sent, and what came of it."""
    if action == "create":
        found = _TICKET_ID_RE.search(cast("str", data.get("reply", "")))
        outcome = f"Created {found.group(0)}" if found else "Submitted"
    else:
        outcome = "Cancelled"
    return {
        "kind": "done",
        "summary": str(fields.get("summary") or form.draft.summary),
        "category": fields.get("category"),
        "priority": fields.get("priority"),
        "outcome": outcome,
    }


def widget_snapshot_html(widget: dict[str, Any]) -> str:
    """A read-only form, card or list: earlier ones in the chat, kept for the record."""
    kind = widget["kind"]
    if kind == "card":
        return f'<div class="sd-snap">{ticket_card_html(widget["ticket"])}</div>'
    if kind == "list":
        rows = "".join(ticket_row_html(t) for t in widget["tickets"])
        return f'<div class="sd-snap sd-snap-list">{rows}</div>'
    if kind == "form":
        draft = widget["form"].draft
        return (
            f'<div class="sd-snap"><b>Support ticket draft</b> · {html.escape(draft.summary)}</div>'
        )
    facts = " · ".join(str(v) for v in (widget.get("category"), widget.get("priority")) if v)
    return (
        f'<div class="sd-snap"><b>Support ticket</b> · {html.escape(widget["summary"])}'
        + (f" · {html.escape(facts)}" if facts else "")
        + f' <span class="sd-snap-out">{html.escape(widget["outcome"])}</span></div>'
    )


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


StatusKind = Literal["answered", "nomatch", "error"]

# Failed backend call -> the service the Employee is told is unavailable.
_FAILED_SERVICE = {
    ("assistant_model", "generate"): "Answer model",
    ("assistant_model", "classify"): "Assistant model",
    ("assistant_model", "draft"): "Ticket drafter",
}
_FAILED_COMPONENT = {
    "assistant_model": "Assistant model",
    "ticketing": "Jira",
    "knowledge_base": "Knowledge base",
    "cache": "Answer cache",
}
_STATUS_TEXT: dict[StatusKind, str] = {
    "answered": "✓ Answered",
    "nomatch": "✗ No match",
    "error": "⚠ Unavailable",
}


@dataclass(frozen=True)
class TurnStatus:
    """How the last turn went, for the header pill and an error reply's label.

    ``mode`` is the knowledge-base search mode the turn used ("Hybrid"), None when it didn't
    search; ``problem`` names what failed on an error ("Answer model unavailable");
    ``cached``: the reply came from the answer cache (answered or not, as first time).
    """

    kind: StatusKind
    mode: str | None = None
    problem: str | None = None
    cached: bool = False

    @property
    def text(self) -> str:
        return _STATUS_TEXT[self.kind]


def failed_service(event: TraceEvent) -> str:
    """The service a failed backend call belongs to, in the Employee's words."""
    return _FAILED_SERVICE.get(
        (event.component, event.action), _FAILED_COMPONENT.get(event.component, "A service")
    )


def turn_status(trace: list[TraceEvent], citations: list[Citation]) -> TurnStatus | None:
    """The outcome of one turn: answered, no match, from the cache, or a service down.

    None for turns that neither searched nor failed (small talk, a ticket list, …): the pill
    then names only the flow. A failed call wins, since the reply is then the polite
    "try again" whatever else ran.
    """
    mode = next(
        (
            m
            for e in trace
            if e.component in ("knowledge_base", "cache")
            and (m := _detail_value(e.detail, "mode")) is not None
        ),
        None,
    )
    label = _SEARCH_MODES[mode][0] if mode in _SEARCH_MODES else None
    failed = next((e for e in trace if not e.ok), None)
    if failed is not None:
        return TurnStatus("error", label, f"{failed_service(failed)} unavailable")
    hit = next((e for e in trace if e.component == "cache" and e.action == "hit"), None)
    if hit is not None:
        answered = _detail_value(hit.detail, "answered") != "no"
        return TurnStatus("answered" if answered else "nomatch", label, cached=True)
    if not any(e.component == "knowledge_base" for e in trace):
        return None
    return TurnStatus("answered" if citations else "nomatch", label)


def problem_label(exc: Exception) -> str:
    """An error reply's label when the console couldn't finish a turn at all."""
    if isinstance(exc, httpx.TransportError):  # includes timeouts
        return "SmartDesk unreachable"
    return "Couldn't finish"


def problem_label_html(problem: str) -> str:
    """The label on top of an error reply; the bubble around it is tinted by CSS."""
    return f'<div class="sd-err-label">⚠ {html.escape(problem)}</div>'


# Outcome -> the chip colour (shared with the "Try these" chips).
_REPLY_CHIP = {"answered": "hit", "nomatch": "miss", "error": "miss"}
_CACHED = "⚡ From cache"


def reply_chips_html(status: TurnStatus) -> str:
    """Chips under a reply: the search mode it used, then how it went."""
    chips = []
    if status.mode:
        chips.append(f'<span class="sd-chip sd-chip-mode">{html.escape(status.mode)}</span>')
    chips.append(f'<span class="sd-chip sd-chip-{_REPLY_CHIP[status.kind]}">{status.text}</span>')
    if status.cached:
        chips.append(f'<span class="sd-chip sd-chip-cache">{_CACHED}</span>')
    return f'<div class="sd-chips sd-reply-chips">{"".join(chips)}</div>'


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
    if event.component == "assistant_model" and event.action == "retry":
        return _retry_step(d)
    if event.component == "assistant_model" and event.action == "classify":
        name, routing = "Intent classifier", True
        detail = f"Classified as {_detail_value(d, 'intent') or 'unknown'}"
    elif event.component == "assistant_model" and event.action == "draft":
        name, routing = "Ticket drafter", False
        if "fallback=plain" in d:
            detail = "Unavailable: using your message as the draft"
        else:
            category, priority = _detail_value(d, "category"), _detail_value(d, "priority")
            parts = ["Wrote the summary and description"]
            if category and category != "-":
                parts.append(f"{category} issue")
            if priority and priority != "-":
                parts.append(f"{priority} priority")
            detail = " · ".join(parts)
    elif event.component == "assistant_model":
        name, routing = "Answer model", False
        detail = f"Writes from {_detail_value(d, 'passages')} passage(s), cites sources"
    elif event.component == "cache":
        name, routing = "Answer cache", False
        if event.action == "hit":
            what = "answer" if _detail_value(d, "answered") != "no" else "refusal"
            stored = _detail_value(d, "stored") or "earlier"
            if _detail_value(d, "mode") == "compare":
                detail = (
                    f"Reused the {what} saved at {stored} · "
                    "searched only for the comparison, no model call"
                )
            else:
                detail = f"Reused the {what} saved at {stored} · no search, no model call"
        elif event.action == "skip":
            detail = _CACHE_SKIPPED.get(
                _detail_value(d, "reason") or "", "Not used for this question: searching afresh"
            )
        else:
            detail = (
                "Saved: Hybrid and Compare reuse this answer next time"
                if _detail_value(d, "mode") in ("hybrid", "compare")
                else "Saved: the same question is answered instantly next time"
            )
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


# A failed OpenAI attempt's call -> the box name, and its error -> what happened.
_RETRY_PARTS = {
    "classifier": "Intent classifier",
    "answer": "Answer model",
    "drafter": "Ticket drafter",
    "embedder": "Embeddings",
}
_RETRY_ERRORS = {
    "timeout": "timed out",
    "connection": "couldn't connect",
    "http_429": "rate-limited",
}


def _retry_step(detail: str) -> TraceStep:
    """A failed model attempt: "Attempt 1/3 timed out after 15.0s · retrying in 0.5s"."""
    part = _detail_value(detail, "part") or ""
    error = _detail_value(detail, "error") or "error"
    happened = _RETRY_ERRORS.get(error, f"failed ({error.replace('http_', 'HTTP ')})")
    attempt, took = _detail_value(detail, "attempt"), _detail_value(detail, "took")
    text = f"Attempt {attempt} {happened} after {took}"
    wait = _detail_value(detail, "wait")
    retrying = wait not in (None, "-")
    text += (
        f" · retrying in {wait}"
        if retrying
        else f" · giving up after {_detail_value(detail, 'elapsed')} in all"
    )
    return TraceStep(f"{_RETRY_PARTS.get(part, 'Assistant model')} retry", text, ok=retrying)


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
    # Reciprocal Rank Fusion: score = 1/(60 + dense rank) + 1/(60 + BM25 rank).
    return TraceStep("BM25 + RRF fusion", " · ".join(moves) or "Kept the dense order")


def _compare_step(event: TraceEvent) -> TraceStep | None:
    """The box a compare search adds: dense alone's ranking beside the hybrid's."""
    d = event.detail
    dense_top, hybrid_top = _detail_value(d, "dense_top"), _detail_value(d, "hybrid_top")
    if event.component != "knowledge_base" or not event.ok or not dense_top or not hybrid_top:
        return None
    # Several passages can come from one document: rank documents, not passages.
    dense = list(dict.fromkeys(doc for doc in dense_top.split(",") if doc != "-"))
    hybrid = list(dict.fromkeys(doc for doc in hybrid_top.split(",") if doc != "-"))
    shared = len(set(dense) & set(hybrid))
    if dense[:1] == hybrid[:1]:
        headline = f"Both put {hybrid[0] if hybrid else 'nothing'} first"
    else:
        headline = "BM25 changed the top result"
    rows = []
    for i in range(max(len(dense), len(hybrid))):
        d_doc = dense[i] if i < len(dense) else ""
        h_doc = hybrid[i] if i < len(hybrid) else ""
        if not h_doc:
            change = ""
        elif h_doc not in dense:
            change = "new"
        else:
            moved = dense.index(h_doc) - i
            change = "same" if moved == 0 else f"up {moved}" if moved > 0 else f"down {-moved}"
        rows.append(RankRow(i + 1, d_doc, h_doc, change, dense_kept=not d_doc or d_doc in hybrid))
    return TraceStep(
        "Dense vs hybrid",
        f"{headline} · {shared} of {len(hybrid)} documents in both lists",
        ranking=tuple(rows),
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
    commented = ""  # the ticket a comment was just added to, this turn
    for event in trace:
        step = _describe(event)
        if event.component == "ticketing" and event.ok:
            words = event.detail.split()
            if event.action == "comment" and "refused" not in words[:2]:
                commented = words[0] if words else ""
                step = TraceStep("Ticketing · comment", step.detail)
            elif event.action == "list" and commented:
                # Not a repeat: the ticket is read back so the card shows the new comment.
                who = _detail_value(event.detail, "on_behalf")
                step = TraceStep(
                    "Ticketing · re-read",
                    f"Read {commented} back so the card shows your comment"
                    + (f", as {who}" if who else ""),
                )
        steps.append(step)
        for extra in (_bm25_step(event), _compare_step(event)):
            if extra is not None:
                steps.append(extra)
    if not steps or not final:
        return steps
    if not all(step.ok for step in steps):
        outcome = "Degraded: try again shortly"
    elif citations:
        outcome = f"Grounded answer · {len(citations)} source(s)"
    elif any(e.component in ("knowledge_base", "cache") for e in trace):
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
    now: datetime,
    route: str | None,
    turn_at: datetime | None,
    email: str | None,
    status: TurnStatus | None = None,
) -> str:
    """The top bar: brand and date, the last turn (time · flow · search mode · outcome),
    and the session's employee. The pill is tinted by the outcome, red when a service
    was down."""
    parts = [flow_label(route)] if turn_at is None else [_time(turn_at), flow_label(route)]
    if status is not None:
        parts += [p for p in (status.mode, status.text) if p]
        if status.cached:
            parts.append(_CACHED)
    pill = " · ".join(parts)
    kind = f" sd-pill-{status.kind}" if status is not None else ""
    who = html.escape(email) if email else "Guest"
    role = "Employee · IT/HR help desk" if email else "Share your email to raise or check tickets"
    return (
        '<div class="sd-header">'
        f'<div><span class="sd-brand">NovaTech · SmartDesk</span>'
        f'<span class="sd-date">{now:%a, %b} {now.day} · {_time(now)}</span></div>'
        f'<div class="sd-pill{kind}">{html.escape(pill)}</div>'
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
            if step.ranking:  # full width under its step: two columns of document ids
                table = _ranking_html(step.ranking)
                rows.append(f'<div class="sd-rank-wrap{cls}"{delay}>{table}</div>')
        if pending:
            rows.append('<div class="sd-link sd-link-loading"></div>' + _LOADER)
        body = "".join(rows)
    return (
        '<div class="sd-card sd-trace"><div class="sd-label">Live trace</div>'
        f'<div class="sd-trace-scroll"><div>{body}</div></div></div>'
    )


_CHANGE_TEXT = {"same": "= same", "new": "★ new"}


def _ranking_html(rows: tuple[RankRow, ...]) -> str:
    """The dense-vs-hybrid table: rank, each search's document, and how the hybrid moved it."""
    if not rows:
        return ""
    head = (
        '<colgroup><col style="width:22px"><col><col></colgroup>'
        "<tr><th>#</th><th>Dense alone</th><th>Hybrid: dense + BM25, fused by RRF</th></tr>"
    )
    body = []
    for row in rows:
        arrows = row.change.replace("up ", "▲ ").replace("down ", "▼ ")
        change = _CHANGE_TEXT.get(row.change, arrows)
        kind = row.change.split(" ")[0] or "none"
        top = ' class="sd-rank-top"' if row.rank == 1 and row.change != "same" else ""
        gone = "" if row.dense_kept else ' class="sd-rank-gone" title="Not in the hybrid list"'
        body.append(
            f"<tr{top}><td>{row.rank}</td><td{gone}>{html.escape(row.dense)}</td>"
            f'<td>{html.escape(row.hybrid)} <span class="sd-chg sd-chg-{kind}">'
            f"{html.escape(change)}</span></td></tr>"
        )
    legend = (
        '<div class="sd-rank-note">▲▼ places BM25 moved it vs dense · ★ new: not in dense\'s '
        "list · <s>struck</s>: dropped by the hybrid · RRF score = 1/(60+dense rank) + "
        "1/(60+BM25 rank)</div>"
    )
    return f'<table class="sd-rank">{head}{"".join(body)}</table>{legend}'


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
  font-weight: 500; border: 1px solid transparent; }
.sd-pill-answered { background: #eaf6ef; color: #1e6b45; border-color: #bfe3cd; }
.sd-pill-nomatch { background: #fff5e0; color: #8a5a00; border-color: #f0d79a; }
.sd-pill-error { background: #fdecea; color: #b42318; border-color: #f5c2bd; }
/* an error reply: a tinted bubble with a label on top */
.sd-err-label { color: #b42318; font-weight: 600; font-size: .85rem; margin-bottom: 2px; }
.st-key-chat_panel [data-testid="stChatMessageContent"]:has(.sd-err-label) {
  background: #fdecea; border: 1px solid #f5c2bd; }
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
.st-key-chat_panel [data-testid="stChatMessageContent"]:has([data-testid="stForm"]),
.st-key-chat_panel [data-testid="stChatMessageContent"]:has([class*="st-key-list_"]) {
  width: 85%; }
.sd-snap { border: 1px solid #e3e0d8; border-radius: 10px; padding: 10px 14px;
  background: #fbfaf7; font-size: .9rem; color: #1d1d1b; }
.sd-snap-list .sd-trow { padding: 3px 0; }
.sd-snap-out { margin-left: 6px; color: #1f7a58; font-weight: 600; }
.st-key-chat_panel [data-testid="stChatMessageContent"]:has(.sd-snap) { width: 85%; }
.sd-outage { display: inline-block; background: #fdecea; color: #b42318;
  border: 1px solid #f4c7c3; border-radius: 999px; padding: 3px 12px; font-size: .85rem;
  font-weight: 600; white-space: nowrap; }
[data-testid="stPopoverBody"]:has(.st-key-tools_panel) { width: min(460px, 90vw); }
.sd-st { display: inline-block; padding: 1px 9px; border-radius: 999px; font-size: .74rem;
  font-weight: 600; margin-left: 6px; vertical-align: 1px; }
.sd-st-open { background: #e4eefb; color: #2459a8; }
.sd-st-progress { background: #fff1d6; color: #8a5a00; }
.sd-st-resolved { background: #dcf2e6; color: #1f7a58; }
.sd-st-closed { background: #ecebe7; color: #6b6963; }
.sd-trow { font-size: .92rem; color: #1d1d1b; }
.sd-trow span:last-child { margin-left: 6px; }
.sd-tcard { color: #1d1d1b; }
.sd-tcard-head { font-size: 1rem; }
.sd-tcard-sum { margin: 4px 0 6px; font-size: .95rem; }
.sd-tcard-facts { display: flex; gap: 14px; font-size: .84rem; color: #4a4843; flex-wrap: wrap; }
.sd-tcard-facts i { font-style: normal; color: #8a8780; margin-right: 3px; }
.sd-tcard-label { margin: 10px 0 4px; font-size: .72rem; letter-spacing: .06em;
  text-transform: uppercase; color: #8a8780; }
.sd-upd { font-size: .88rem; padding: 6px 10px; border-radius: 8px; background: #f6f5f1;
  margin-bottom: 4px; }
.sd-upd-me { background: #eef4ff; }
.sd-upd-none { color: #8a8780; font-style: italic; }
.sd-rank-wrap { margin: 6px 0 2px 0; padding: 8px 12px; background: #fbfaf7;
  border: 1px solid #ece9e1; border-radius: 10px; }
.sd-rank { border-collapse: collapse; width: 100%; table-layout: fixed; font-size: .8rem;
  color: #2b2a27; }
.sd-rank th { text-align: left; font-weight: 600; color: #8a8780; font-size: .72rem;
  text-transform: uppercase; letter-spacing: .04em; padding: 2px 10px 3px 0;
  border-bottom: 1px solid #e3e0d8; }
.sd-rank td { padding: 3px 10px 3px 0; border-bottom: 1px solid #f0ede6; vertical-align: top;
  font-family: ui-monospace, "SFMono-Regular", Consolas, monospace; overflow-wrap: anywhere; }
.sd-rank tr:last-child td { border-bottom: 0; }
.sd-rank td:first-child, .sd-rank th:first-child { color: #8a8780; padding-right: 8px; }
.sd-rank tr.sd-rank-top td { background: #fff4e5; }
.sd-rank td.sd-rank-gone { color: #a9a69e; text-decoration: line-through; }
.sd-chg { font-family: "Source Sans Pro", sans-serif; font-weight: 600; font-size: .76rem;
  white-space: nowrap; }
.sd-chg-up { color: #1f7a58; }
.sd-chg-down { color: #b4532a; }
.sd-chg-new { color: #6a4bb5; }
.sd-chg-same { color: #8a8780; font-weight: 400; }
.sd-rank-note { color: #8a8780; font-size: .74rem; margin-top: 4px; }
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
.sd-c-cache { background: #3d2a33; color: #f0b8cf; }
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
.sd-chips { display: flex; flex-wrap: wrap; gap: 6px; margin: -4px 0 6px; }
.sd-chip { font-size: .75rem; padding: 1px 9px; border-radius: 999px; border: 1px solid;
  white-space: nowrap; }
.sd-chip-hit { color: #1e6b45; background: #eaf6ef; border-color: #bfe3cd; }
.sd-chip-other { color: #8a5a00; background: #fff5e0; border-color: #f0d79a; }
.sd-chip-miss { color: #b42318; background: #fdecea; border-color: #f5c2bd; }
.sd-chip-sent { border-width: 2px; font-weight: 600; }
.sd-chip-cache { color: #2a4a8a; background: #eef2fb; border-color: #c9d6f0; }
.sd-chip-mode { color: #4a4843; background: #f7f6f2; border-color: #d9d6cf; }
.sd-reply-chips { margin: 6px 0 2px; }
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
    "hybrid": ("Hybrid", "Both, fused by RRF (the default): meaning and keywords together."),
    "compare": ("Compare", "Answers with hybrid, and shows dense alone's ranking beside it."),
}


def demo_caption(prompt: DemoPrompt) -> str:
    """The line under a demo prompt in the panel: the mode it switches to, then what to expect."""
    mode = f"Switches to {_SEARCH_MODES[prompt.mode][0]}" if prompt.mode else "Any mode"
    return f"**{mode}** · {prompt.note}"


_CHIP_MODES: tuple[tuple[CheckedMode, str], ...] = (
    ("dense", "Dense"),
    ("bm25", "BM25"),
    ("hybrid", "Hybrid"),
)


def demo_chips_html(prompt: DemoPrompt) -> str:
    """Chips under a demo prompt: what each search mode does with it, from its checked
    ``expect``, so a deliberate miss is visible before it is sent.

    Green "answers" when a passage clears the cut-off, amber "other doc" when it answers but
    from a different document than the other modes, red "no match" when nothing clears the
    cut-off. The mode the prompt is sent with is outlined (Compare sends hybrid and shows
    dense beside it). Empty when nothing is recorded, e.g. ticket prompts.
    """
    if not prompt.expect:
        return ""
    docs = [e.doc for e in prompt.expect.values() if e.answered and e.doc]
    usual = max(set(docs), key=docs.count) if docs else None
    sent: set[str | None] = {"dense", "hybrid"} if prompt.mode == "compare" else {prompt.mode}
    chips = []
    for mode, label in _CHIP_MODES:
        exp = prompt.expect.get(mode)
        if exp is None:
            continue
        if not exp.answered:
            kind, text = "miss", "✗ no match"
        elif usual and exp.doc and exp.doc != usual:
            kind, text = "other", "≈ other doc"
        else:
            kind, text = "hit", "✓ answers"
        title = f"{label}: {exp.doc}" if exp.answered and exp.doc else label
        cls = f"sd-chip sd-chip-{kind}" + (" sd-chip-sent" if mode in sent else "")
        chips.append(f'<span class="{cls}" title="{html.escape(title)}">{label} {text}</span>')
    return f'<div class="sd-chips">{"".join(chips)}</div>'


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
    state.setdefault("status", None)  # TurnStatus of the last turn, for the header pill
    state.setdefault("steps", [])
    state.setdefault("audit", [])  # list[AuditTurn]

    def clear_answer_cache() -> None:
        """Resilience drills: empty the shared answer cache, and say so in the trace."""
        pressed = TraceStep("Resilience drills", "Clear answer cache pressed")
        try:
            cleared = post_clear_cache(api_url())
        except httpx.HTTPError as exc:
            _log.warning("Clearing the answer cache failed: %r", exc)
            st.toast(friendly_error(exc), icon=":material/error:")
            state.steps = [pressed, TraceStep("Answer cache", "Couldn't clear it", ok=False)]
            return
        noun = "answer" if cleared == 1 else "answers"
        st.toast(f"Cleared {cleared} saved {noun}", icon=":material/delete_sweep:")
        state.steps = [
            pressed,
            TraceStep(
                "Answer cache",
                f"Cleared {cleared} saved {noun}: every question is searched and answered afresh",
            ),
        ]

    def refresh_sessions() -> None:
        """Resilience drills: re-read the backend's session limits and counts."""
        try:
            state.session_stats = get_session_stats(api_url())
        except httpx.HTTPError as exc:
            _log.warning("Reading the session limits failed: %r", exc)
            state.session_stats = None

    def apply_session_limits() -> None:
        """Resilience drills: apply the time-to-live and cap typed in, and say so."""
        ttl, cap = int(state.session_ttl_input), int(state.session_cap_input)
        pressed = TraceStep("Resilience drills", "Apply session limits pressed")
        try:
            stats = post_session_limits(api_url(), ttl, cap)
        except httpx.HTTPError as exc:
            _log.warning("Changing the session limits failed: %r", exc)
            st.toast(friendly_error(exc), icon=":material/error:")
            state.steps = [pressed, TraceStep("Sessions", "Couldn't change the limits", ok=False)]
            return
        state.session_stats = stats
        st.toast(
            f"Sessions: idle expiry {duration_text(ttl)}, at most {cap}",
            icon=":material/timer:",
        )
        state.steps = [
            pressed,
            TraceStep(
                "Sessions",
                f"Idle expiry {duration_text(ttl)}, at most {cap} live: "
                f"{stats['active']} live now, {stats['expired']} expired, "
                f"{stats['evicted']} closed for room",
            ),
        ]

    def queue_demo(prompt: DemoPrompt) -> None:
        """A demo prompt was clicked: switch the search mode, and send it on this rerun."""
        if prompt.mode:
            state.search_mode = prompt.mode
        state.queued_demo = prompt
        # A popover under a new key starts closed: the panel shuts so the reply is in view.
        state.demo_round = state.get("demo_round", 0) + 1

    def draw_session_limits() -> None:
        """The drills panel's session limits: what's live, and a TTL and cap to try."""
        st.markdown("**Session limits**")
        st.caption(
            "Each browser tab is a session on the backend. An idle session expires, and past "
            "the cap the least recently used is closed. To see it: set the idle expiry to "
            "30 s, wait, then send a message; or set the cap to 1 and chat from a second tab. "
            "Applies to every session until the backend restarts."
        )
        if "session_stats" not in state:
            refresh_sessions()
        stats = state.session_stats
        if stats is None:
            st.caption("Couldn't read the session limits from the backend.")
            st.button("Retry", key="session_refresh_retry", on_click=refresh_sessions)
            return
        state.setdefault("session_ttl_input", stats["ttl_seconds"])
        state.setdefault("session_cap_input", stats["max_sessions"])
        st.markdown(session_stats_text(stats))
        ttl_col, cap_col = st.columns(2)
        ttl_col.number_input(
            "Idle expiry (seconds, 0 = never)",
            min_value=0,
            step=30,
            key="session_ttl_input",
        )
        cap_col.number_input("Max sessions", min_value=1, step=1, key="session_cap_input")
        apply_col, refresh_col = st.columns(2)
        apply_col.button(
            "Apply limits",
            icon=":material/timer:",
            key="session_apply",
            on_click=apply_session_limits,
        )
        refresh_col.button(
            "Refresh",
            icon=":material/refresh:",
            key="session_refresh",
            on_click=refresh_sessions,
        )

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
                        if chips := demo_chips_html(demo):
                            st.html(chips)
        with (
            st.popover("Resilience drills", icon=":material/science:", disabled=busy),
            st.container(key="tools_panel", gap="small"),
        ):
            st.markdown("**Simulate an outage**")
            st.caption(
                "Makes one service fail for your own turns only, to show graceful "
                "degradation. Other sessions are unaffected."
            )
            st.radio(
                "Simulate an outage",
                options=list(OUTAGES),
                format_func=lambda key: OUTAGES[key][0],
                captions=[note for _, note in OUTAGES.values()],
                key="outage",
                label_visibility="collapsed",
            )
            st.number_input(
                "Assistant timeout for my turns (seconds)",
                min_value=0,
                max_value=OPENAI_TIMEOUT_MAX,
                step=1,
                key="openai_timeout",
                help="How long each model request may wait before it counts as failed and is "
                "retried (3 tries in all). 0 uses the server's OPENAI_TIMEOUT_SECONDS, 15 s by "
                "default. Your own turns only.",
            )
            st.markdown("**Answer cache**")
            st.caption(
                "Repeat questions are answered from a cache shared by every session. Clear it "
                "to show a fresh search and answer."
            )
            st.button(
                "Clear answer cache",
                icon=":material/delete_sweep:",
                key="clear_cache",
                on_click=clear_answer_cache,
            )
            draw_session_limits()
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
        drill = outage_choice(state.get("outage"))
        if drill is not None:
            st.html(
                f'<span class="sd-outage">Simulated outage: {html.escape(OUTAGES[drill][0])}'
                "</span>",
                width="content",
            )
        if (seconds := timeout_choice(state.get("openai_timeout"))) is not None:
            st.html(
                f'<span class="sd-outage">Assistant timeout: {seconds:g} s</span>',
                width="content",
            )
        return mode

    header_slot = st.empty()
    # Drawn further down, once we know whether a message is being sent this run.
    toolbar = st.container(horizontal=True, vertical_alignment="center", key="toolbar")
    left, right = st.columns([1, 1.05], gap="medium")
    with right, st.container(key="side_panel", gap="small"):
        trace_slot = st.empty()
        audit_slot = st.empty()

    def render(*, animate_from: int | None = None, pending: bool = False) -> None:
        header_slot.html(
            header_html(datetime.now(), state.route, state.turn_at, state.email, state.status)
        )
        trace_slot.html(trace_html(state.steps, animate_from=animate_from, pending=pending))
        audit_slot.html(audit_html(state.audit, animate=animate_from is not None))

    render()  # current state at once, so nothing looks stale while a turn is processed

    def next_key() -> int:
        state.ui_round = state.get("ui_round", 0) + 1
        return int(state.ui_round)

    def draw_ticket_form(form: TicketForm, k: str) -> tuple[str, dict[str, object]] | None:
        """The drafted ticket as an editable form; returns the action and fields on submit."""
        draft = form.draft
        categories = [_NOT_SET, *(c.value for c in Category)]
        priorities = [_NOT_SET, *(p.value for p in Priority)]
        category = draft.category.value if draft.category else None
        priority = draft.priority.value if draft.priority else None
        with st.form(key=f"{k}_form", border=True):
            st.markdown("**Support ticket** · review and edit")
            st.text_input("Your email", value=str(draft.email), disabled=True, key=f"{k}_email")
            summary = st.text_input(
                "Summary (one line)", value=draft.summary, max_chars=120, key=f"{k}_summary"
            )
            description = st.text_area(
                "Description (add any details)",
                value=draft.description,
                height=120,
                key=f"{k}_description",
            )
            col_c, col_p = st.columns(2)
            with col_c:
                chosen_c = st.selectbox(
                    "Category",
                    categories,
                    index=categories.index(category or _NOT_SET),
                    key=f"{k}_category",
                )
                st.caption(suggestion_caption("category", category, form.reasons))
            with col_p:
                chosen_p = st.selectbox(
                    "Priority",
                    priorities,
                    index=priorities.index(priority or _NOT_SET),
                    key=f"{k}_priority",
                )
                st.caption(suggestion_caption("priority", priority, form.reasons))
            create_col, cancel_col = st.columns([1, 1])
            with create_col:
                create = st.form_submit_button(
                    "Create ticket", type="primary", icon=":material/confirmation_number:"
                )
            with cancel_col:
                cancel = st.form_submit_button("Cancel")
        if create:
            return "create", form_fields(summary, description, chosen_c, chosen_p)
        if cancel:
            return "cancel", {}
        return None

    def draw_ticket_card(ticket: Ticket, k: str) -> tuple[str, str] | None:
        """One ticket's live status and updates, with a box to comment; returns the action."""
        with st.container(border=True, key=f"{k}_box"):
            st.html(ticket_card_html(ticket))
            with st.form(key=f"{k}_form", border=False, clear_on_submit=True):
                text = st.text_area(
                    "Add a comment for the support team",
                    placeholder="e.g. It also happens on my second monitor.",
                    height=80,
                    key=f"{k}_comment",
                )
                post_col, refresh_col = st.columns([1, 1])
                with post_col:
                    post = st.form_submit_button(
                        "Post comment", type="primary", icon=":material/send:"
                    )
                with refresh_col:
                    refresh = st.form_submit_button("Refresh status", icon=":material/refresh:")
        if post:
            return ("comment", text.strip()) if text.strip() else ("empty", "")
        if refresh:
            return "view", ""
        return None

    def draw_ticket_list(tickets: list[Ticket], k: str) -> str | None:
        """The employee's tickets, each with an Open button; returns the id clicked."""
        clicked = None
        with st.container(border=True, key=k):
            for t in tickets:
                row_text, row_button = st.columns([5, 1], vertical_alignment="center")
                with row_text:
                    st.html(ticket_row_html(t))
                with row_button:
                    if st.button("Open", key=f"{k}_{t.id}"):
                        clicked = t.id
        return clicked

    def draw_widget(widget: dict[str, Any], live: bool) -> tuple[str, object] | None:
        """A message's form, card or list: interactive only on the newest one."""
        kind, key = widget["kind"], widget.get("key", 0)
        if not live:
            st.html(widget_snapshot_html(widget))
            return None
        if kind == "form":
            got = draw_ticket_form(widget["form"], f"ticket_{key}")
            return None if got is None else ("form", got)
        if kind == "card":
            card_got = draw_ticket_card(widget["ticket"], f"card_{key}")
            return None if card_got is None else ("card", card_got)
        if kind == "list":
            opened = draw_ticket_list(widget["tickets"], f"list_{key}")
            return None if opened is None else ("list", opened)
        st.html(widget_snapshot_html(widget))
        return None

    def show_text(text: str, status: TurnStatus | None) -> None:
        """A chat line, with chips for the search mode and outcome under a reply that has
        them; an error reply also gets a label on top and, by CSS, a tinted bubble."""
        if status is not None and status.problem:
            st.html(problem_label_html(status.problem))
            text = text.removeprefix("⚠️ ")
        st.markdown(as_markdown(text))
        if status is not None:
            st.html(reply_chips_html(status))

    active = active_widget_index(state.messages)
    action: tuple[str, object] | None = None
    with left:
        chat = st.container(border=True, height=640, key="chat_panel")
        chat.html('<div class="sd-label">SmartDesk chat</div>')
        for i, turn in enumerate(state.messages):
            with chat.chat_message(turn["role"]):
                show_text(turn["text"], turn.get("status"))
                if turn["citations"]:
                    with st.expander("Sources"):
                        st.markdown(citations_markdown(turn["citations"]))
                widget = turn.get("widget")
                if widget is not None:
                    got = draw_widget(widget, live=i == active)
                    if got is not None:
                        action = got

    def finish_action(
        said: str | None,
        first: TraceStep,
        call: Callable[[], dict[str, object]],
        apply: Callable[[dict[str, object]], str | None],
    ) -> None:
        """Run a form or button action and show its result on the lines below.

        ``apply`` updates the anchored widget in place and returns the chat text to add
        (None adds no line, e.g. a refresh). ``said`` is the employee's line (None: none).
        """
        if said is not None:
            state.messages.append({"role": "user", "text": said, "citations": []})
        sent_at = datetime.now()
        try:
            with st.spinner("Working…"):
                data = call()
        except httpx.HTTPError as exc:
            _log.warning("Ticket action failed: %r", exc)
            stale = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (
                404,
                409,
            )
            text = (
                "That's no longer waiting (it was already done, cancelled, or the session "
                "ended). Ask again to start over."
                if stale
                else friendly_error(exc)
            )
            if stale and active is not None:
                state.messages[active]["widget"] = None
            failed = None if stale else TurnStatus("error", problem=problem_label(exc))
            state.messages.append(
                {"role": "assistant", "text": text, "citations": [], "status": failed}
            )
            state.status = failed
            state.steps = [first, TraceStep("Reply", "Didn't finish: see the chat", ok=False)]
        else:
            parsed = [parse_event(e) for e in cast("list[object]", data.get("trace", []))]
            trace = [e for e in parsed if e is not None]
            status = turn_status(trace, [])
            line = apply(data)
            if line is not None:
                state.messages.append({"role": "assistant", "text": line, "citations": []})
            if status is not None and state.messages[-1]["role"] == "assistant":
                state.messages[-1]["status"] = status  # e.g. the polite "try again" line
            state.route = cast("str | None", data.get("route"))
            state.turn_at = datetime.now()
            state.status = status
            state.steps = [first, *trace_steps(trace, [])]
            if trace:
                state.audit = [*state.audit, AuditTurn(sent_at, said or first.detail, trace)]
        st.rerun()

    def new_line(data: dict[str, object]) -> str | None:
        """Add the reply as a new line, with any form, card or list it carries."""
        widget = widget_from(data, next_key())
        state.messages.append(
            {
                "role": "assistant",
                "text": widget_intro(data, cast("str", data["reply"])),
                "citations": [],
                "widget": widget,
            }
        )
        return None

    session = state.session_id
    anchored = state.messages[active] if active is not None else None
    drill = outage_choice(state.get("outage"))
    if action is not None and anchored is not None and session:
        kind, payload = action
        w = anchored["widget"]
        if kind == "form":
            form_action, fields = cast("tuple[str, dict[str, object]]", payload)
            if form_action == "create" and not (fields["summary"] and fields["description"]):
                st.toast("Please fill in the summary and description.", icon=":material/warning:")
            else:

                def apply_form(data: dict[str, object]) -> str | None:
                    if data.get("ticket_draft") is not None:  # e.g. Jira was down: keep editing
                        anchored["widget"] = widget_from(data, next_key())
                        return cast("str", data["reply"])
                    anchored["widget"] = submitted_widget(w["form"], fields, form_action, data)
                    return cast("str", data["reply"])

                finish_action(
                    f"Create ticket: {fields['summary']}"
                    if form_action == "create"
                    else "Cancel the ticket",
                    TraceStep(
                        "Ticket form",
                        "Create ticket pressed" if form_action == "create" else "Cancel pressed",
                    ),
                    lambda: post_ticket_form(
                        api_url(),
                        session,
                        form_action,
                        fields if form_action == "create" else None,
                        outage=drill,
                    ),
                    apply_form,
                )
        elif kind == "card":
            card_action, text = cast("tuple[str, str]", payload)
            ticket: Ticket = w["ticket"]

            def apply_card(data: dict[str, object]) -> str | None:
                fresh = ticket_from(data)
                if fresh is not None and fresh.id == ticket.id:
                    w["ticket"] = fresh  # the card updates in place
                return cast("str", data["reply"]) if card_action == "comment" else None

            if card_action == "empty":
                st.toast("Type a comment first.", icon=":material/warning:")
            elif card_action == "comment":
                finish_action(
                    f"Comment on {ticket.id}: {text}",
                    TraceStep("Ticket card", f"Post comment pressed on {ticket.id}"),
                    lambda: post_ticket_action(
                        api_url(),
                        "comment",
                        {
                            "session_id": session,
                            "ticket_id": ticket.id,
                            "text": text,
                            "simulate_outage": drill,
                        },
                    ),
                    apply_card,
                )
            else:
                st.toast(f"Refreshed {ticket.id}", icon=":material/refresh:")
                finish_action(
                    None,
                    TraceStep("Ticket card", f"Refresh status pressed on {ticket.id}"),
                    lambda: post_ticket_action(
                        api_url(),
                        "view",
                        {"session_id": session, "ticket_id": ticket.id, "simulate_outage": drill},
                    ),
                    apply_card,
                )
        elif kind == "list":
            opened = cast("str", payload)
            finish_action(
                f"Open {opened}",
                TraceStep("Ticket list", f"Open pressed on {opened}"),
                lambda: post_ticket_action(
                    api_url(),
                    "view",
                    {"session_id": session, "ticket_id": opened, "simulate_outage": drill},
                ),
                new_line,
            )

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
                data, ended = send_turn(
                    api_url(),
                    prompt,
                    state.session_id,
                    on_event,
                    search_mode=search_mode,
                    outage=outage_choice(state.get("outage")),
                    openai_timeout=timeout_choice(state.get("openai_timeout")),
                )
            except (httpx.HTTPError, StreamError) as exc:
                _log.warning("SmartDesk turn failed: %r", exc)  # details for the operator
                error = friendly_error(exc)
                failed = TurnStatus("error", problem=problem_label(exc))
                with working.container():
                    show_text(error, failed)
                state.messages.append(
                    {"role": "assistant", "text": error, "citations": [], "status": failed}
                )
                state.status = failed
                state.turn_at = datetime.now()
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
                parsed = [parse_event(e) for e in cast("list[object]", data.get("trace", []))]
                trace = [e for e in parsed if e is not None]
                widget = widget_from(data, next_key())
                reply = widget_intro(data, cast("str", data["reply"]))
                note = cache_note(trace)
                if note:
                    reply = f"{reply}\n\n{note}"
                if ended is not None:
                    reply = f"{reply}\n\n{_SESSION_RESTARTED[ended]}"
                status = turn_status(trace, citations)
                with working.container():
                    show_text(reply, status)
                if citations:
                    with st.expander("Sources"):
                        st.markdown(citations_markdown(citations))
                state.messages.append(
                    {
                        "role": "assistant",
                        "text": reply,
                        "citations": citations,
                        "widget": widget,
                        "status": status,
                    }
                )
                state.status = status
                state.email = cast("str | None", data.get("email"))
                state.route = cast("str | None", data.get("route"))
                state.turn_at = datetime.now()
                restart = [] if ended is None else [TraceStep("Session", _SESSION_TRACE[ended])]
                state.steps = [first, *restart, *trace_steps(trace, citations)]
                if trace:
                    state.audit = [*state.audit, AuditTurn(sent_at, prompt, trace)]
                if ended is not None and "session_stats" in state:
                    refresh_sessions()  # the drills panel's counts just changed
                render(animate_from=shown)  # the steps already shown stay; the Reply fades in
        # Redraw once the turn is over, so the toolbar locked for it unlocks again.
        time.sleep(_UNLOCK_DELAY)
        st.rerun()


if __name__ == "__main__":
    run()
