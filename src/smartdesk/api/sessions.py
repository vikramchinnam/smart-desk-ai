"""The backend's session registry: live conversations by id, bounded in time and number.

Each browser client's :class:`~smartdesk.agent.conversation.Conversation` lives in process,
addressed by an opaque session id (see :mod:`smartdesk.api.main` for why). Left alone that
map only grows, so the registry bounds it two ways:

- **Idle time-to-live.** A session unused for ``ttl_seconds`` expires (0 turns expiry off).
- **A cap.** At most ``max_sessions`` live at once; making room drops the least recently
  used session.

Ended sessions are swept whenever the registry is used (no background thread). A recently
ended id is remembered with *why* it ended, so the client can say "your session expired"
rather than a bare "unknown". The limits can be changed while the server runs, which the
console's Resilience drills use to demonstrate expiry and eviction.
"""

import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")

EndReason = Literal["expired", "evicted"]

# How many ended session ids are remembered (with their reason) for the client's benefit.
_ENDED_MEMORY = 1024


class SessionLimits(BaseModel):
    """How long an idle session lives and how many may live at once."""

    ttl_seconds: int = Field(default=3600, ge=0)
    """Idle seconds before a session expires; 0 means sessions never expire."""
    max_sessions: int = Field(default=500, ge=1)
    """The most sessions alive at once; the least recently used is dropped to make room."""


class SessionStats(BaseModel):
    """The registry's limits and what it holds, for the console and the API."""

    ttl_seconds: int
    max_sessions: int
    active: int
    expired: int
    """Sessions that have expired since the server started."""
    evicted: int
    """Sessions dropped to stay under the cap since the server started."""


class SessionEnded(KeyError):
    """A session id the registry no longer holds; ``reason`` is None if it was never known."""

    def __init__(self, session_id: str, reason: EndReason | None) -> None:
        super().__init__(session_id)
        self.session_id = session_id
        self.reason = reason


@dataclass
class _Entry(Generic[T]):
    value: T
    last_used: float


class SessionRegistry(Generic[T]):
    """A thread-safe map of session id -> live session, with an idle TTL and a cap.

    ``factory`` builds a new session's value; ``clock`` (monotonic seconds) is injected so
    tests can move time. Entries are kept oldest-used first, so sweeping and eviction only
    touch the sessions they remove.
    """

    def __init__(
        self,
        factory: Callable[[], T],
        limits: SessionLimits | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._factory = factory
        self._limits = limits or SessionLimits()
        self._clock = clock
        self._sessions: OrderedDict[str, _Entry[T]] = OrderedDict()
        self._ended: OrderedDict[str, EndReason] = OrderedDict()
        self._expired = 0
        self._evicted = 0
        self._lock = threading.Lock()

    @property
    def limits(self) -> SessionLimits:
        return self._limits

    def configure(self, limits: SessionLimits) -> SessionStats:
        """Apply new limits at once: sessions now past them end immediately."""
        with self._lock:
            self._limits = limits
            self._sweep(self._clock())
            self._trim(limits.max_sessions)
            return self._stats()

    def stats(self) -> SessionStats:
        with self._lock:
            self._sweep(self._clock())
            return self._stats()

    def new(self) -> tuple[str, T]:
        """Create a fresh session, making room under the cap if needed."""
        value = self._factory()  # outside the lock: building a conversation can be slow
        session_id = uuid.uuid4().hex
        with self._lock:
            now = self._clock()
            self._sweep(now)
            self._trim(self._limits.max_sessions - 1)
            self._sessions[session_id] = _Entry(value, now)
        return session_id, value

    def get(self, session_id: str) -> T:
        """Fetch a live session and mark it used.

        Raises:
            SessionEnded: if the id has expired, was evicted, or was never known.
        """
        with self._lock:
            now = self._clock()
            self._sweep(now)
            entry = self._sessions.get(session_id)
            if entry is None:
                raise SessionEnded(session_id, self._ended.get(session_id))
            entry.last_used = now
            self._sessions.move_to_end(session_id)
            return entry.value

    def resolve(self, session_id: str | None) -> tuple[str, T]:
        """The session for ``session_id``, or a new one when it is None.

        Raises:
            SessionEnded: if a non-None ``session_id`` is not live.
        """
        if session_id is None:
            return self.new()
        return session_id, self.get(session_id)

    def __len__(self) -> int:
        with self._lock:
            return len(self._sessions)

    # -- internals; the caller holds the lock ---------------------------------------------

    def _sweep(self, now: float) -> None:
        ttl = self._limits.ttl_seconds
        if ttl == 0:
            return
        while self._sessions:
            session_id, entry = next(iter(self._sessions.items()))
            if now - entry.last_used < ttl:
                return
            self._end(session_id, "expired")

    def _trim(self, keep: int) -> None:
        while len(self._sessions) > max(keep, 0):
            self._end(next(iter(self._sessions)), "evicted")

    def _end(self, session_id: str, reason: EndReason) -> None:
        del self._sessions[session_id]
        if reason == "expired":
            self._expired += 1
        else:
            self._evicted += 1
        self._ended[session_id] = reason
        while len(self._ended) > _ENDED_MEMORY:
            self._ended.popitem(last=False)

    def _stats(self) -> SessionStats:
        return SessionStats(
            ttl_seconds=self._limits.ttl_seconds,
            max_sessions=self._limits.max_sessions,
            active=len(self._sessions),
            expired=self._expired,
            evicted=self._evicted,
        )
