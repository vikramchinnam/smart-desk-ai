"""FastAPI backend: the SmartDesk agent behind one HTTP endpoint (spec §3, T10).

The backend is deliberately thin. It owns no business logic — every turn is delegated to a
:class:`~smartdesk.agent.conversation.Conversation`, the same object the ``chat`` CLI drives
— and adds only what a network front door needs: a session registry so each browser client
keeps its own multi-turn memory, and request/response schemas.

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
import uuid
from collections.abc import Callable, Iterator
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from smartdesk.agent.conversation import Conversation, Reply
from smartdesk.agent.trace import TraceEvent
from smartdesk.config import Settings, get_settings
from smartdesk.models import Citation
from smartdesk.retrieval.switch import SearchMode
from smartdesk.wiring import build_conversation

ConversationFactory = Callable[[], Conversation]


_log = logging.getLogger(__name__)


class ChatRequest(BaseModel):
    """One turn from a client: the message, and the session it belongs to (if continuing)."""

    message: str = Field(min_length=1)
    session_id: str | None = None
    search_mode: SearchMode | None = None
    """How to search the knowledge base from this turn on; omit to keep the session's mode."""


class ChatResponse(BaseModel):
    """SmartDesk's reply for a turn, plus the session id the client must echo back next turn."""

    session_id: str
    reply: str
    citations: list[Citation] = []
    email: str | None = None
    route: str | None = None
    trace: list[TraceEvent] = []


class _SessionRegistry:
    """A process-local map of session id -> live :class:`Conversation`.

    Guarded by a lock so concurrent requests (FastAPI serves sync handlers from a threadpool)
    create and fetch sessions safely. Conversations themselves are driven one turn at a time
    per session by well-behaved clients; the lock protects the registry, not a single
    conversation's internal state.
    """

    def __init__(self, factory: ConversationFactory) -> None:
        self._factory = factory
        self._sessions: dict[str, Conversation] = {}
        self._lock = threading.Lock()

    def new(self) -> tuple[str, Conversation]:
        """Create a fresh session and return its id and conversation."""
        conversation = self._factory()
        session_id = uuid.uuid4().hex
        with self._lock:
            self._sessions[session_id] = conversation
        return session_id, conversation

    def get(self, session_id: str) -> Conversation | None:
        """Fetch an existing session's conversation, or None if the id is unknown."""
        with self._lock:
            return self._sessions.get(session_id)

    def resolve(self, session_id: str | None) -> tuple[str, Conversation]:
        """Return the conversation for ``session_id``, creating a new session if it is None.

        Raises:
            KeyError: if a non-None ``session_id`` is not a known session.
        """
        if session_id is None:
            return self.new()
        conversation = self.get(session_id)
        if conversation is None:
            raise KeyError(session_id)
        return session_id, conversation


def create_app(factory: ConversationFactory) -> FastAPI:
    """Build the FastAPI app, wiring new conversations through ``factory``.

    ``factory`` is called once per new session; injecting it keeps the app testable offline.
    """
    app = FastAPI(
        title="SmartDesk AI",
        description="First-line IT/HR help desk agent — RAG answers, escalation, ticket status.",
        version="0.1.0",
    )
    registry = _SessionRegistry(factory)

    @app.get("/health")
    def health() -> dict[str, str]:
        """Liveness probe — no agent dependencies touched."""
        return {"status": "ok"}

    @app.post("/chat", response_model=ChatResponse)
    def chat(request: ChatRequest) -> ChatResponse:
        """Advance a conversation by one turn.

        Omit ``session_id`` to start a new session; the response returns the id to reuse on
        every following turn so the session's memory (identity, pending confirmation, …) is
        carried forward.
        """
        try:
            session_id, conversation = registry.resolve(request.session_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Unknown session_id.") from None
        try:
            reply = _send(conversation, request)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return ChatResponse(
            session_id=session_id,
            reply=reply.text,
            citations=reply.citations,
            email=conversation.email,
            route=reply.route,
            trace=reply.trace,
        )

    @app.post("/chat/stream")
    def chat_stream(request: ChatRequest) -> StreamingResponse:
        """Advance a conversation by one turn, streaming its trace as it happens.

        The response is newline-delimited JSON: one ``{"type": "event", "event": …}`` line
        per trace event, the moment it is recorded, then a final ``{"type": "reply", …}``
        line with the same fields as ``/chat``. If the turn fails unexpectedly the last line
        is ``{"type": "error", "detail": …}``.
        """
        try:
            session_id, conversation = registry.resolve(request.session_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Unknown session_id.") from None

        lines: queue.Queue[str | None] = queue.Queue()

        def turn() -> None:
            try:
                reply = _send(
                    conversation,
                    request,
                    lambda e: lines.put(
                        json.dumps({"type": "event", "event": e.model_dump(mode="json")})
                    ),
                )
                final = ChatResponse(
                    session_id=session_id,
                    reply=reply.text,
                    citations=reply.citations,
                    email=conversation.email,
                    route=reply.route,
                    trace=reply.trace,
                )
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


def _production_factory() -> ConversationFactory:
    """A factory that builds live conversations, loading configuration lazily on first use.

    Settings are resolved once, on the first new session, not at import time — so importing
    this module never requires an API key, and a misconfiguration surfaces as a clear error
    on the first request rather than crashing the server at startup.
    """
    settings_cache: list[Settings] = []  # one-slot cache; populated on first call

    def factory() -> Conversation:
        if not settings_cache:
            settings_cache.append(get_settings())
        return build_conversation(settings_cache[0])

    return factory


app = create_app(_production_factory())
