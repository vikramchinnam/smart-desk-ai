"""The answer cache: a repeated knowledge-base question skips the search and the model.

Offline: the cache runs on a fake clock, and the conversation tests drive the real graph
with counting fakes for the retriever and the answer model, so "no search, no model call"
on a hit is proved by call counts, not inferred from the trace.
"""

import threading
from datetime import datetime

import pytest

from smartdesk.agent.answer import REFUSAL, AskResult
from smartdesk.agent.cache import AnswerCache, normalize
from smartdesk.agent.conversation import Conversation
from smartdesk.agent.intents import Intent
from smartdesk.agent.nodes import AgentDeps
from smartdesk.agent.trace import TraceRecorder
from smartdesk.models import ChunkMetadata, Citation, DocType, Domain, RetrievedChunk
from smartdesk.ticketing.email_map import EmailTicketMap
from smartdesk.ticketing.fake_adapter import FakeTicketing

_NOON = datetime(2026, 12, 22, 12, 0, 0)
_ANSWER = AskResult(
    answered=True,
    answer="Use the Self-Service Password Portal [1].",
    citations=[Citation(doc_id="it-password-reset", title="Password Reset")],
)


class _Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def _cache(clock: _Clock | None = None, **kwargs: float) -> AnswerCache:
    return AnswerCache(clock=clock or _Clock(), now=lambda: _NOON, **kwargs)  # type: ignore[arg-type]


# -- the cache ----------------------------------------------------------------------------


def test_normalize_ignores_case_spacing_quotes_and_end_punctuation() -> None:
    assert normalize("  How do I   reset my password?? ") == "how do i reset my password"
    assert normalize("“What’s the WFH policy?”") == "what's the wfh policy"
    assert normalize("?!") == ""


def test_the_same_question_in_other_words_of_case_and_spacing_hits() -> None:
    cache = _cache()
    cache.put("How do I reset my password?", "hybrid", _ANSWER)

    hit = cache.get("how do i reset my  password", "hybrid")
    assert hit is not None and hit.result == _ANSWER and hit.stored_at == _NOON


def test_answers_are_kept_apart_by_search_mode() -> None:
    cache = _cache()
    cache.put("q?", "dense", _ANSWER)
    assert cache.get("q?", "bm25") is None
    assert cache.get("q?", "dense") is not None


def test_messages_with_an_email_or_nothing_to_match_are_never_cached() -> None:
    cache = _cache()
    assert cache.put("I'm dana@novatech.example, how do I reset?", "hybrid", _ANSWER) is None
    assert cache.put("   ", "hybrid", _ANSWER) is None
    assert len(cache) == 0


def test_compare_shares_hybrids_answers_but_always_searches() -> None:
    cache = _cache()
    cache.put("q?", "hybrid", _ANSWER)
    assert cache.get("q?", "compare") is not None  # Compare answers from the hybrid ranking
    assert cache.needs_search("compare") and not cache.needs_search("hybrid")


def test_an_entry_expires_after_its_time_to_live() -> None:
    clock = _Clock()
    cache = _cache(clock, ttl_seconds=60)
    cache.put("q?", "hybrid", _ANSWER)

    clock.t = 59.9
    assert cache.get("q?", "hybrid") is not None
    clock.t = 60.0
    assert cache.get("q?", "hybrid") is None
    assert len(cache) == 0  # the expired entry is dropped, not just hidden


def test_the_least_recently_used_entry_is_evicted_first() -> None:
    cache = _cache(max_entries=2)
    cache.put("a", "hybrid", _ANSWER)
    cache.put("b", "hybrid", _ANSWER)
    cache.get("a", "hybrid")  # "a" is now the most recently used
    cache.put("c", "hybrid", _ANSWER)

    assert cache.get("b", "hybrid") is None
    assert cache.get("a", "hybrid") is not None and cache.get("c", "hybrid") is not None


def test_invalid_limits_are_refused() -> None:
    with pytest.raises(ValueError):
        AnswerCache(ttl_seconds=0)
    with pytest.raises(ValueError):
        AnswerCache(max_entries=0)


def test_concurrent_writers_never_exceed_the_size_limit() -> None:
    cache = AnswerCache(max_entries=50)

    def write(n: int) -> None:
        for i in range(200):
            cache.put(f"q{n}-{i}", "hybrid", _ANSWER)

    threads = [threading.Thread(target=write, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(cache) == 50


# -- through the conversation -------------------------------------------------------------


class _Classifier:
    def classify(self, message: str, history: list[tuple[str, str]]) -> Intent:
        return Intent.ANSWER


class _CountingRetriever:
    def __init__(self, score: float = 0.9) -> None:
        self.calls, self.mode, self._score = 0, "hybrid", score

    def use(self, mode: str) -> None:
        self.mode = mode

    def retrieve(self, question: str, k: int = 5) -> list[RetrievedChunk]:
        self.calls += 1
        meta = ChunkMetadata(
            doc_id="it-password-reset",
            title="Password Reset",
            domain=Domain.IT,
            doc_type=DocType.PROCEDURE,
            section="Self-service",
            source="kb/it/password-reset.md",
        )
        text = "Use the Self-Service Password Portal."
        return [RetrievedChunk(text=text, metadata=meta, score=self._score, rank=1)]


class _CountingAnswerer:
    def __init__(self) -> None:
        self.calls = 0

    def generate(self, question: str, chunks: list[RetrievedChunk]) -> str:
        self.calls += 1
        return "Use the Self-Service Password Portal [1]."


def _conversation(
    cache: AnswerCache | None, retriever: _CountingRetriever, answerer: _CountingAnswerer
) -> Conversation:
    deps = AgentDeps(
        retriever=retriever,
        answerer=answerer,
        port=FakeTicketing(),
        email_map=EmailTicketMap(":memory:"),
        classifier=_Classifier(),
        answer_cache=cache,
    )
    return Conversation(deps, TraceRecorder(clock=lambda: _NOON))


def test_a_repeated_question_skips_the_search_and_the_model_and_says_so() -> None:
    retriever, answerer = _CountingRetriever(), _CountingAnswerer()
    convo = _conversation(_cache(), retriever, answerer)

    first = convo.send("How do I reset my password?")
    second = convo.send("how do I reset my password")

    assert (retriever.calls, answerer.calls) == (1, 1)  # the second turn made neither call
    assert second.text == first.text and second.citations == first.citations
    assert [(e.component, e.action) for e in first.trace][-1] == ("cache", "store")
    assert [(e.component, e.action, e.detail) for e in second.trace] == [
        ("assistant_model", "classify", "intent=answer"),
        ("router", "route", "answer"),
        ("cache", "hit", "stored=12:00:00  mode=hybrid  answered=yes"),
    ]


def test_sessions_sharing_a_cache_reuse_each_others_answers() -> None:
    cache, answerer = _cache(), _CountingAnswerer()
    _conversation(cache, _CountingRetriever(), answerer).send("How do I reset my password?")
    _conversation(cache, _CountingRetriever(), answerer).send("How do I reset my password?")
    assert answerer.calls == 1


def test_a_cached_refusal_still_offers_a_ticket() -> None:
    retriever, answerer = _CountingRetriever(score=0.1), _CountingAnswerer()
    convo = _conversation(_cache(), retriever, answerer)
    convo.send("How do I connect to the office printer?")
    again = convo.send("How do I connect to the office printer?")

    assert again.text == REFUSAL
    assert again.trace[-1].detail.endswith("answered=no")
    assert retriever.calls == 1
    # The offer is live: "yes" goes on to ask for an email, as after a fresh refusal.
    assert "email" in convo.send("yes").text.lower()


def test_switching_to_another_ranking_searches_afresh() -> None:
    retriever, answerer = _CountingRetriever(), _CountingAnswerer()
    convo = _conversation(_cache(), retriever, answerer)
    convo.send("How do I reset my password?")
    convo.send("How do I reset my password?", search_mode="dense")
    assert retriever.calls == 2


def test_without_a_cache_every_question_is_answered_afresh() -> None:
    retriever, answerer = _CountingRetriever(), _CountingAnswerer()
    convo = _conversation(None, retriever, answerer)
    convo.send("How do I reset my password?")
    reply = convo.send("How do I reset my password?")
    assert (retriever.calls, answerer.calls) == (2, 2)
    assert all(e.component != "cache" for e in reply.trace)


def test_compare_reuses_a_cached_answer_but_still_runs_its_search() -> None:
    retriever, answerer = _CountingRetriever(), _CountingAnswerer()
    convo = _conversation(_cache(), retriever, answerer)
    convo.send("How do I reset my password?")  # hybrid: searched, answered, stored
    again = convo.send("How do I reset my password?", search_mode="compare")
    once_more = convo.send("How do I reset my password?")  # still in Compare

    assert answerer.calls == 1  # the model ran only for the first turn
    assert retriever.calls == 3  # but Compare searched both times, for its ranking table
    assert [(e.component, e.action) for e in again.trace][2:] == [
        ("knowledge_base", "search"),
        ("cache", "hit"),
    ]
    assert again.text == once_more.text


def test_an_answer_first_written_in_compare_is_reused_by_hybrid() -> None:
    retriever, answerer = _CountingRetriever(), _CountingAnswerer()
    convo = _conversation(_cache(), retriever, answerer)
    first = convo.send("How do I reset my password?", search_mode="compare")
    hybrid = convo.send("How do I reset my password?", search_mode="hybrid")

    assert [(e.component, e.action) for e in first.trace][-1] == ("cache", "store")
    assert [(e.component, e.action) for e in hybrid.trace][2:] == [("cache", "hit")]
    assert (retriever.calls, answerer.calls) == (1, 1)


def test_a_message_with_an_email_says_why_the_cache_was_not_used() -> None:
    reply = _conversation(_cache(), _CountingRetriever(), _CountingAnswerer()).send(
        "I'm dana@novatech.example, how do I reset my password?"
    )
    skips = [e.detail for e in reply.trace if e.component == "cache"]
    assert skips == ["reason=email  mode=hybrid"]
