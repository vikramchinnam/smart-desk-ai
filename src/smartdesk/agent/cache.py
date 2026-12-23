"""Answer cache: reuse a knowledge-base answer when the same question comes back.

A knowledge-base answer depends only on the question, the search mode and the index, not on
who asks or on the earlier turns (the answer node reads the current message alone). So one
cache, shared by every session in the process, can hand back the stored answer and skip both
the search and the answer model. A refusal is cached too: the node still turns it into a
ticket offer.

**Compare mode shares Hybrid's answers.** Compare answers from the hybrid ranking, so its
answer is the Hybrid one. But its point is the fresh dense-versus-hybrid table, so the node
still runs the search in Compare (see :meth:`AnswerCache.needs_search`) and reuses only the
answer, skipping the answer model, which is the slow, costly part.

**A message containing an email address is never cached.** Answers are shared across
sessions, and the answer model can echo details from the question back.

Questions match after :func:`normalize` (case, spacing, curly quotes and surrounding
punctuation ignored), so "How do I reset my password?" and "how do i reset my password"
share an entry. Entries expire after ``ttl_seconds`` and the least recently used go first
beyond ``max_entries``. The cache lives in memory: restarting the backend (needed after
``smartdesk ingest`` anyway, to reload the BM25 corpus) empties it, so a stored answer never
outlives the index it came from.
"""

from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from smartdesk.agent.answer import AskResult

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_EDGE = " \t\n\"'“”‘’.,!?;:…"
# Compare answers from the hybrid ranking: the same answer as Hybrid, so one shared entry.
_SAME_ANSWER_AS = {"compare": "hybrid"}
_SEARCH_ANYWAY = {"compare"}  # the turn shows the ranking itself, so search even on a hit


def normalize(question: str) -> str:
    """The question as the cache sees it: case-folded, single-spaced, straight apostrophes,
    and no quotes or punctuation at either end."""
    text = question.replace("’", "'").replace("‘", "'").casefold()
    return " ".join(text.split()).strip(_EDGE)


@dataclass(frozen=True)
class CachedAnswer:
    """A stored answer and when it was stored (shown in the trace)."""

    result: AskResult
    stored_at: datetime


class AnswerStore(Protocol):
    """The seam the answer node uses (satisfied by :class:`AnswerCache`)."""

    def get(self, question: str, mode: str | None) -> CachedAnswer | None: ...

    def put(self, question: str, mode: str | None, result: AskResult) -> CachedAnswer | None: ...

    def skip_reason(self, question: str, mode: str | None) -> str | None: ...

    def needs_search(self, mode: str | None) -> bool: ...


class AnswerCache:
    """In-memory, thread-safe LRU cache of answers with a time-to-live."""

    def __init__(
        self,
        *,
        ttl_seconds: float = 3600.0,
        max_entries: int = 256,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = datetime.now,
    ) -> None:
        if ttl_seconds <= 0 or max_entries <= 0:
            raise ValueError("ttl_seconds and max_entries must both be positive")
        self._ttl, self._max = ttl_seconds, max_entries
        self._clock, self._now = clock, now
        self._entries: OrderedDict[tuple[str, str | None], tuple[float, CachedAnswer]]
        self._entries = OrderedDict()
        # /chat/stream runs each turn on a worker thread, and sessions share this cache.
        self._lock = threading.Lock()

    @staticmethod
    def skip_reason(question: str, mode: str | None) -> str | None:
        """Why an answer to ``question`` is never cached (``email`` or ``empty``), or None
        when it may be stored and shared."""
        if _EMAIL_RE.search(question):
            return "email"
        if not normalize(question):
            return "empty"
        return None

    @staticmethod
    def needs_search(mode: str | None) -> bool:
        """Whether a turn in ``mode`` must search even when the answer is cached (Compare:
        the turn shows the dense-versus-hybrid ranking itself)."""
        return mode in _SEARCH_ANYWAY

    @staticmethod
    def _key(question: str, mode: str | None) -> tuple[str, str | None]:
        return normalize(question), _SAME_ANSWER_AS.get(mode or "", mode)

    @classmethod
    def cacheable(cls, question: str, mode: str | None) -> bool:
        """Whether an answer to ``question`` in ``mode`` may be stored and shared."""
        return cls.skip_reason(question, mode) is None

    def get(self, question: str, mode: str | None) -> CachedAnswer | None:
        """The stored answer, or None if there is none, it expired, or it is not cacheable."""
        if not self.cacheable(question, mode):
            return None
        key = self._key(question, mode)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            expires, cached = entry
            if self._clock() >= expires:
                del self._entries[key]
                return None
            self._entries.move_to_end(key)  # recently used: evicted last
            return cached

    def put(self, question: str, mode: str | None, result: AskResult) -> CachedAnswer | None:
        """Store ``result``; returns what was stored, or None if it is not cacheable."""
        if not self.cacheable(question, mode):
            return None
        key = self._key(question, mode)
        cached = CachedAnswer(result=result, stored_at=self._now())
        with self._lock:
            self._entries[key] = (self._clock() + self._ttl, cached)
            self._entries.move_to_end(key)
            while len(self._entries) > self._max:
                self._entries.popitem(last=False)
        return cached

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)
