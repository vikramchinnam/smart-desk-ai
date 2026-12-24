"""FastAPI backend: the SmartDesk agent behind one HTTP endpoint (spec §3, T10).

The backend is deliberately thin. It owns no business logic — every turn is delegated to a
:class:`~smartdesk.agent.conversation.Conversation`, the same object the ``chat`` CLI drives
— and adds only what a network front door needs: a session registry so each browser client
keeps its own multi-turn memory (bounded by an idle time-to-live and a cap, see
:mod:`smartdesk.api.sessions`), and request/response schemas.

Why a server-side session registry rather than a stateless endpoint? A ``Conversation``
holds live Pydantic domain state across turns (an in-flight ticket draft awaiting
confirmation, a multi-ticket selection) that is intentionally never serialised (see
:mod:`smartdesk.agent.graph`). Keeping the object in process and addressing it by an opaque
session id preserves the human-in-the-loop and selection guarantees end-to-end, without
leaking draft/ticket state onto the wire. The registry is in-memory and single-process:
right for the demo and for a single-worker deployment; cross-process session sharing is a
documented, deferred concern (spec §3).

The app is built by :func:`create_app`, which takes a *factory* for new conversations, so
tests inject a scripted fake with no API key or network (see ``tests/test_api.py``). The
module-level :data:`app` wires the production factory lazily, so importing this module (as
``uvicorn`` and the Streamlit client do) never requires configuration to be present.
"""

import json
import logging
import queue
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from smartdesk.agent.cache import AnswerCache
from smartdesk.agent.conversation import Conversation, NoDraftError, Reply, TicketEdits
from smartdesk.agent.trace import TraceEvent
from smartdesk.api.sessions import SessionEnded, SessionLimits, SessionRegistry, SessionStats
from smartdesk.config import Settings, get_session_settings, get_settings
from smartdesk.models import Citation, Ticket, TicketDraft
from smartdesk.resilience import Outage, simulated_outage
from smartdesk.retrieval.switch import SearchMode
from smartdesk.wiring import build_answer_cache, build_conversation

ConversationFactory = Callable[[], Conversation]


_log = logging.getLogger(__name__)


class ChatRequest(BaseModel):
    """One turn from a client: the message, and the session it belongs to (if continuing)."""

    message: str = Field(min_length=1)
    session_id: str | None = None
    search_mode: SearchMode | None = None
    """How to search the knowledge base from this turn on; omit to keep the session's mode."""
    simulate_outage: Outage | None = None
    """Demo drill: make this backend look unreachable for this turn only (see resilience)."""
    openai_timeout: float | None = Field(default=None, gt=0, le=600)
    """Demo drill: this turn's per-request OpenAI timeout in seconds; omit for the configured
    ``OPENAI_TIMEOUT_SECONDS``."""


class ChatResponse(BaseModel):
    """SmartDesk's reply for a turn, plus the session id the client must echo back next turn."""

    session_id: str
    reply: str
    citations: list[Citation] = []
    email: str | None = None
    route: str | None = None
    trace: list[TraceEvent] = []
    ticket_draft: TicketDraft | None = None
    """A ticket awaiting confirmation: show it as a form and submit it to ``/chat/ticket``."""
    draft_reasons: dict[str, str] = {}
    ticket_view: Ticket | None = None
    """One ticket this turn opened: show it as a card (comments go to ``/chat/ticket/comment``)."""
    ticket_choices: list[Ticket] = []
    """Tickets listed to choose from (open one with ``/chat/ticket/view``)."""

    @classmethod
    def of(cls, session_id: str, conversation: Conversation, reply: Reply) -> "ChatResponse":
        return cls(
            session_id=session_id,
            reply=reply.text,
            citations=reply.citations,
            email=conversation.email,
            route=reply.route,
            trace=reply.trace,
            ticket_draft=reply.ticket_draft,
            draft_reasons=reply.draft_reasons,
            ticket_view=reply.ticket_view,
            ticket_choices=reply.ticket_choices,
        )


class TicketViewRequest(BaseModel):
    """Open one of the session's own tickets (a list's Open or a card's Refresh button)."""

    session_id: str
    ticket_id: str = Field(min_length=1)
    simulate_outage: Outage | None = None


class TicketCommentRequest(TicketViewRequest):
    """Add the employee's comment to one of their own tickets (a card's Post comment)."""

    text: str = Field(min_length=1, max_length=5000)


class TicketFormRequest(BaseModel):
    """The ticket form, submitted: create the drafted ticket with these fields, or cancel."""

    session_id: str
    action: Literal["create", "cancel"]
    fields: TicketEdits | None = None
    """Required to create; the reporter email always stays the session's."""
    simulate_outage: Outage | None = None


SESSION_ENDED_HEADER = "X-Session-Ended"
"""On a 404 for a session id: ``expired``, ``evicted`` or ``unknown`` (e.g. after a restart)."""

_ENDED_DETAIL = {
    None: "Unknown session_id.",
    "expired": "Session expired: it was idle longer than the session time-to-live.",
    "evicted": "Session closed: the session limit was reached and it was the least recent.",
}


def create_app(
    factory: ConversationFactory,
    *,
    clear_cache: Callable[[], int] | None = None,
    session_limits: SessionLimits | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> FastAPI:
    """Build the FastAPI app, wiring new conversations through ``factory``.

    ``factory`` is called once per new session; injecting it keeps the app testable offline.
    ``clear_cache`` empties the shared answer cache and returns how many answers it held.
    ``session_limits`` bounds the session registry (idle TTL and cap); ``clock`` drives its
    expiry, injected so tests can move time.
    """
    app = FastAPI(
        title="SmartDesk AI",
        description="First-line IT/HR help desk agent — RAG answers, escalation, ticket status.",
        version="0.1.0",
    )
    registry: SessionRegistry[Conversation] = SessionRegistry(factory, session_limits, clock=clock)

    def resolve(session_id: str | None) -> tuple[str, Conversation]:
        """The request's conversation; 404 says whether the session expired or was closed."""
        try:
            return registry.resolve(session_id)
        except SessionEnded as exc:
            raise HTTPException(
                status_code=404,
                detail=_ENDED_DETAIL[exc.reason],
                headers={SESSION_ENDED_HEADER: exc.reason or "unknown"},
            ) from None

    @app.get("/health")
    def health() -> dict[str, str]:
        """Liveness probe — no agent dependencies touched."""
        return {"status": "ok"}

    @app.post("/cache/clear")
    def cache_clear() -> dict[str, int]:
        """Empty the shared answer cache, so every question is searched and answered afresh."""
        return {"cleared": clear_cache() if clear_cache is not None else 0}

    @app.get("/sessions", response_model=SessionStats)
    def sessions() -> SessionStats:
        """The session limits in force and how many sessions are live, expired and evicted."""
        return registry.stats()

    @app.post("/sessions/limits", response_model=SessionStats)
    def sessions_limits(limits: SessionLimits) -> SessionStats:
        """Change the session limits while the server runs (the console's Resilience drills).

        Applies at once to every session: any now idle past the TTL, or over the cap, ends.
        A restart goes back to ``SESSION_TTL_SECONDS`` / ``SESSION_MAX_COUNT``.
        """
        return registry.configure(limits)

    @app.post("/chat", response_model=ChatResponse)
    def chat(request: ChatRequest) -> ChatResponse:
        """Advance a conversation by one turn.

        Omit ``session_id`` to start a new session; the response returns the id to reuse on
        every following turn so the session's memory (identity, pending confirmation, …) is
        carried forward.
        """
        session_id, conversation = resolve(request.session_id)
        try:
            with simulated_outage(request.simulate_outage, openai_timeout=request.openai_timeout):
                reply = _send(conversation, request)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return ChatResponse.of(session_id, conversation, reply)

    @app.post("/chat/ticket", response_model=ChatResponse)
    def chat_ticket(request: TicketFormRequest) -> ChatResponse:
        """Create (or cancel) the ticket drafted in this session, from its form.

        Pressing *Create ticket* is the employee's explicit confirmation, the same
        human-in-the-loop step as replying "yes"; nothing is created any other way.
        409 if no draft is waiting (already created, cancelled, or the chat moved on).
        """
        session_id, conversation = resolve(request.session_id)
        if request.action == "create" and request.fields is None:
            raise HTTPException(status_code=422, detail="Creating a ticket needs its fields.")
        edits = request.fields if request.action == "create" else None
        try:
            with simulated_outage(request.simulate_outage):
                reply = conversation.submit_ticket(edits)
        except NoDraftError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        return ChatResponse.of(session_id, conversation, reply)

    @app.post("/chat/ticket/view", response_model=ChatResponse)
    def chat_ticket_view(request: TicketViewRequest) -> ChatResponse:
        """Show one of the employee's own tickets with its live status and updates."""
        session_id, conversation = resolve(request.session_id)
        with simulated_outage(request.simulate_outage):
            reply = conversation.view_ticket(request.ticket_id)
        return ChatResponse.of(session_id, conversation, reply)

    @app.post("/chat/ticket/comment", response_model=ChatResponse)
    def chat_ticket_comment(request: TicketCommentRequest) -> ChatResponse:
        """Add a comment to one of the employee's own tickets, then show it again.

        Pressing *Post comment* is the explicit confirmation. Ownership is checked in code
        by the ticketing adapter; someone else's ticket gets the same reply as a missing one.
        """
        session_id, conversation = resolve(request.session_id)
        try:
            with simulated_outage(request.simulate_outage):
                reply = conversation.comment_on_ticket(request.ticket_id, request.text)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return ChatResponse.of(session_id, conversation, reply)

    @app.post("/chat/stream")
    def chat_stream(request: ChatRequest) -> StreamingResponse:
        """Advance a conversation by one turn, streaming its trace as it happens.

        The response is newline-delimited JSON: one ``{"type": "event", "event": …}`` line
        per trace event, the moment it is recorded, then a final ``{"type": "reply", …}``
        line with the same fields as ``/chat``. If the turn fails unexpectedly the last line
        is ``{"type": "error", "detail": …}``.
        """
        session_id, conversation = resolve(request.session_id)

        lines: queue.Queue[str | None] = queue.Queue()

        def turn() -> None:
            try:
                with simulated_outage(  # this thread's context
                    request.simulate_outage, openai_timeout=request.openai_timeout
                ):
                    reply = _send(
                        conversation,
                        request,
                        lambda e: lines.put(
                            json.dumps({"type": "event", "event": e.model_dump(mode="json")})
                        ),
                    )
                final = ChatResponse.of(session_id, conversation, reply)
                lines.put(json.dumps({"type": "reply", **final.model_dump(mode="json")}))
            except Exception:  # noqa: BLE001 - reported to the client as the stream's last line
                _log.exception("Streamed turn failed")  # the details stay in the server log
                lines.put(json.dumps({"type": "error", "detail": "The turn failed unexpectedly."}))
            finally:
                lines.put(None)

        def stream() -> Iterator[str]:
            threading.Thread(target=turn, daemon=True).start()
            while (line := lines.get()) is not None:
                yield line + "\n"

        return StreamingResponse(stream(), media_type="application/x-ndjson")

    return app


def _send(
    conversation: Conversation,
    request: ChatRequest,
    on_event: Callable[[TraceEvent], None] | None = None,
) -> Reply:
    """Run one turn, passing the search mode only when the client chose one."""
    kwargs: dict[str, Any] = {} if on_event is None else {"on_event": on_event}
    if request.search_mode is not None:
        kwargs["search_mode"] = request.search_mode
    return conversation.send(request.message, **kwargs)


class _ProductionFactory:
    """Builds live conversations sharing one answer cache, which it can also clear.

    Settings are resolved once, on the first new session, not at import time — so importing
    this module never requires an API key, and a misconfiguration surfaces as a clear error
    on the first request rather than crashing the server at startup.
    """

    def __init__(self) -> None:
        self._settings: Settings | None = None
        # One answer cache for every session: a knowledge-base answer doesn't depend on who
        # asks.
        self._answer_cache: AnswerCache | None = None

    def __call__(self) -> Conversation:
        if self._settings is None:
            self._settings = get_settings()
            self._answer_cache = build_answer_cache(self._settings)
        return build_conversation(self._settings, answer_cache=self._answer_cache)

    def clear_cache(self) -> int:
        """Empty the shared answer cache; returns how many answers it held."""
        cache = self._answer_cache
        if cache is None:
            return 0
        held = len(cache)
        cache.clear()
        return held


def _session_limits() -> SessionLimits:
    """The session limits from ``SESSION_TTL_SECONDS`` / ``SESSION_MAX_COUNT``.

    Read at import with no secrets needed; an invalid value fails startup with a message
    naming it.
    """
    loaded = get_session_settings()
    return SessionLimits(
        ttl_seconds=loaded.session_ttl_seconds, max_sessions=loaded.session_max_count
    )


_factory = _ProductionFactory()
app = create_app(_factory, clear_cache=_factory.clear_cache, session_limits=_session_limits())
