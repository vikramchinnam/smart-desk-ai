"""Per-turn trace of what the agent did: the route it chose and every backend call it made.

A :class:`TraceRecorder` collects :class:`TraceEvent` records for one turn. It is fed from
two places, neither of which touches node logic:

- the graph's conditional edge records the **route** chosen for the turn
  (see :func:`~smartdesk.agent.graph.build_graph`), and
- :func:`traced_deps` wraps each injected dependency (intent classifier, knowledge-base
  retriever, answer model, ticketing port) in a thin proxy that records each call and its
  outcome, then delegates unchanged.

A third, :meth:`TraceRecorder.record_retry`, records each failed OpenAI attempt that
:func:`~smartdesk.resilience.call_openai` reports while the turn runs, so a timeout and its
retries show up step by step.

The :class:`~smartdesk.agent.conversation.Conversation` facade drains the recorder after
each turn and returns the events on its ``Reply``, so the API and the Streamlit UI can show
a live trace and an audit log. Event details carry counts, ids and the session email the
call ran as — never message text or ticket content.
"""

from collections.abc import Callable
from datetime import datetime
from typing import Literal, TypeVar

from pydantic import BaseModel

from smartdesk.agent.answer import Answerer, AskResult, Retriever
from smartdesk.agent.cache import AnswerStore, CachedAnswer
from smartdesk.agent.drafter import TicketDrafter, TicketFields
from smartdesk.agent.intents import Intent, IntentClassifier
from smartdesk.agent.nodes import AgentDeps
from smartdesk.models import RetrievedChunk, Ticket, TicketDraft
from smartdesk.resilience import RetryAttempt, ServiceError
from smartdesk.ticketing.port import TicketingPort

Component = Literal["router", "assistant_model", "knowledge_base", "ticketing", "cache"]

_T = TypeVar("_T")


class TraceEvent(BaseModel):
    """One step of a turn: which component acted, what it did, and a short outcome."""

    at: datetime
    component: Component
    action: str
    detail: str = ""
    ok: bool = True


class TraceRecorder:
    """Collects the events of the turn in progress; :meth:`drain` hands them over and resets."""

    def __init__(self, clock: Callable[[], datetime] = datetime.now) -> None:
        self._clock = clock
        self._events: list[TraceEvent] = []
        self._listener: Callable[[TraceEvent], None] | None = None

    def listen(self, listener: Callable[[TraceEvent], None] | None) -> None:
        """Hand each event to ``listener`` the moment it is recorded (None to stop).

        This is what lets a client show the trace step by step while the turn runs.
        """
        self._listener = listener

    def record(
        self, component: Component, action: str, detail: str = "", *, ok: bool = True
    ) -> None:
        event = TraceEvent(
            at=self._clock(), component=component, action=action, detail=detail, ok=ok
        )
        self._events.append(event)
        if self._listener is not None:
            self._listener(event)

    def record_retry(self, attempt: RetryAttempt) -> None:
        """Record one failed OpenAI attempt (``wait=-``: no retry follows)."""
        wait = "-" if attempt.wait is None else f"{attempt.wait:.1f}s"
        self.record(
            "assistant_model",
            "retry",
            _join(
                f"part={attempt.part}",
                f"attempt={attempt.attempt}/{attempt.attempts}",
                f"error={attempt.error}",
                f"took={attempt.took:.1f}s",
                f"elapsed={attempt.elapsed:.1f}s",
                f"wait={wait}",
            ),
        )

    def drain(self) -> list[TraceEvent]:
        events, self._events = self._events, []
        return events

    def call(
        self,
        component: Component,
        action: str,
        fn: Callable[[], _T],
        describe: Callable[[_T], str],
        context: str = "",
    ) -> _T:
        """Run ``fn``, record its outcome via ``describe``, and return its result.

        A :class:`ServiceError` is recorded as a failed event and re-raised, so the trace
        shows which backend was down when the turn degrades.
        """
        try:
            result = fn()
        except ServiceError:
            self.record(component, action, _join("unavailable", context), ok=False)
            raise
        self.record(component, action, _join(describe(result), context))
        return result


def _join(*parts: str) -> str:
    return "  ".join(p for p in parts if p)


class _TracedClassifier:
    def __init__(self, inner: IntentClassifier, rec: TraceRecorder) -> None:
        self._inner, self._rec = inner, rec

    def classify(self, message: str, history: list[tuple[str, str]]) -> Intent:
        return self._rec.call(
            "assistant_model",
            "classify",
            lambda: self._inner.classify(message, history),
            lambda intent: f"intent={intent.value}",
        )


class _TracedDrafter:
    """Records the drafted category and priority; an outage is recorded as handled, since
    the node falls back to the plain draft and the turn carries on."""

    def __init__(self, inner: TicketDrafter, rec: TraceRecorder) -> None:
        self._inner, self._rec = inner, rec

    def draft(self, issue: str, history: list[tuple[str, str]]) -> TicketFields:
        try:
            fields = self._inner.draft(issue, history)
        except ServiceError:
            self._rec.record("assistant_model", "draft", "unavailable  fallback=plain")
            raise
        self._rec.record(
            "assistant_model",
            "draft",
            _join(
                f"category={fields.category.value if fields.category else '-'}",
                f"priority={fields.priority.value if fields.priority else '-'}",
                f"summary_chars={len(fields.summary)}",
            ),
        )
        return fields


class _TracedRetriever:
    def __init__(self, inner: Retriever, rec: TraceRecorder) -> None:
        self._inner, self._rec = inner, rec

    @property
    def mode(self) -> str | None:
        """The wrapped retriever's search mode, so the answer cache keys on it."""
        return getattr(self._inner, "mode", None)

    def retrieve(self, question: str, k: int = 5) -> list[RetrievedChunk]:
        mode = getattr(self._inner, "mode", None)

        def describe(chunks: list[RetrievedChunk]) -> str:
            top = f"  top={max(c.score for c in chunks):.2f}" if chunks else ""
            detail = f"hits={len(chunks)}{top}"
            if mode:
                detail += f"  mode={mode}"
            if mode in ("hybrid", "compare"):
                detail += _bm25_effect(chunks)
            compared = getattr(self._inner, "compared", None)
            if mode == "compare" and compared is not None:
                detail += f"  dense_top={_doc_list(compared)}  hybrid_top={_doc_list(chunks)}"
            return detail

        return self._rec.call(
            "knowledge_base", "search", lambda: self._inner.retrieve(question, k=k), describe
        )


def _bm25_effect(chunks: list[RetrievedChunk]) -> str:
    """What fusing in BM25 changed versus dense alone, for the top results.

    A result BM25 moved up ranks higher than its dense rank (or wasn't in the dense ranking
    at all); one it moved down ranks lower. ``lift`` / ``drop`` name the biggest move each
    way as ``doc_id:dense_rank>hybrid_rank``.
    """
    up = [c for c in chunks if c.dense_rank is None or c.rank < c.dense_rank]
    down = [c for c in chunks if c.dense_rank is not None and c.rank > c.dense_rank]
    detail = f"  bm25_up={len(up)}  bm25_down={len(down)}"
    if up:
        c = max(up, key=lambda c: (c.dense_rank or len(chunks) + 1) - c.rank)
        detail += f"  lift={c.metadata.doc_id}:{c.dense_rank or '-'}>{c.rank}"
    if down:
        c = max(down, key=lambda c: c.rank - (c.dense_rank or 0))
        detail += f"  drop={c.metadata.doc_id}:{c.dense_rank}>{c.rank}"
    return detail


def _doc_list(chunks: list[RetrievedChunk]) -> str:
    """The doc ids of ranked chunks, comma-separated (``-`` for none)."""
    return ",".join(c.metadata.doc_id for c in chunks) or "-"


class _TracedAnswerer:
    def __init__(self, inner: Answerer, rec: TraceRecorder) -> None:
        self._inner, self._rec = inner, rec

    def generate(self, question: str, chunks: list[RetrievedChunk]) -> str:
        return self._rec.call(
            "assistant_model",
            "generate",
            lambda: self._inner.generate(question, chunks),
            lambda _answer: f"passages={len(chunks)}",
        )


class _TracedPort:
    def __init__(self, inner: TicketingPort, rec: TraceRecorder) -> None:
        self._inner, self._rec = inner, rec

    def create_ticket(self, draft: TicketDraft) -> Ticket:
        return self._rec.call(
            "ticketing",
            "create",
            lambda: self._inner.create_ticket(draft),
            lambda ticket: ticket.id,
            f"on_behalf={draft.email}",
        )

    def list_tickets_for(self, email: str) -> list[Ticket]:
        return self._rec.call(
            "ticketing",
            "list",
            lambda: self._inner.list_tickets_for(email),
            lambda tickets: f"tickets={len(tickets)}",
            f"on_behalf={email}",
        )

    def add_comment(self, email: str, ticket_id: str, text: str) -> bool:
        return self._rec.call(
            "ticketing",
            "comment",
            lambda: self._inner.add_comment(email, ticket_id, text),
            lambda posted: ticket_id if posted else f"{ticket_id} refused",
            f"on_behalf={email}",
        )


class _TracedCache:
    """Records a hit (and when the answer was stored), a store, or why the cache was skipped.

    A plain miss leaves no step of its own: the search that follows shows, then the store.
    """

    def __init__(self, inner: AnswerStore, rec: TraceRecorder) -> None:
        self._inner, self._rec = inner, rec

    def get(self, question: str, mode: str | None) -> CachedAnswer | None:
        reason = self._inner.skip_reason(question, mode)
        if reason is not None:
            self._rec.record("cache", "skip", _join(f"reason={reason}", _mode(mode)))
            return None
        hit = self._inner.get(question, mode)
        if hit is not None:
            answered = "yes" if hit.result.answered else "no"
            self._rec.record(
                "cache",
                "hit",
                _join(f"stored={hit.stored_at:%H:%M:%S}", _mode(mode), f"answered={answered}"),
            )
        return hit

    def put(self, question: str, mode: str | None, result: AskResult) -> CachedAnswer | None:
        stored = self._inner.put(question, mode, result)
        if stored is not None:
            self._rec.record("cache", "store", _mode(mode))
        return stored

    def skip_reason(self, question: str, mode: str | None) -> str | None:
        return self._inner.skip_reason(question, mode)

    def needs_search(self, mode: str | None) -> bool:
        return self._inner.needs_search(mode)


def _mode(mode: str | None) -> str:
    return f"mode={mode}" if mode else ""


def traced_deps(deps: AgentDeps, recorder: TraceRecorder) -> AgentDeps:
    """``deps`` with every backend wrapped so each call is recorded on ``recorder``."""
    return AgentDeps(
        retriever=_TracedRetriever(deps.retriever, recorder),
        answerer=_TracedAnswerer(deps.answerer, recorder),
        port=_TracedPort(deps.port, recorder),
        email_map=deps.email_map,
        classifier=_TracedClassifier(deps.classifier, recorder),
        answer_cache=(
            None if deps.answer_cache is None else _TracedCache(deps.answer_cache, recorder)
        ),
        drafter=None if deps.drafter is None else _TracedDrafter(deps.drafter, recorder),
    )
