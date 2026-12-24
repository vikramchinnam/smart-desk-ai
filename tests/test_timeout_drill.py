"""Timeout drills: real OpenAI requests that hang, a per-turn timeout, and the retry trace.

Unlike the outage drills (``test_outage_drill.py``), these do not short-circuit: requests go
through the real client and transport. Where a test only needs to see *where* a request went
and with *what* timeout, the real HTTP transport is replaced with one that records the
request and answers it; the hung-call test sends real requests to the local black hole.
The backoff pause is skipped in every test, so only the timeouts themselves take time.
"""

import importlib
import logging
from typing import Any

import openai
import pytest
from fastapi.testclient import TestClient

from smartdesk import resilience
from smartdesk.agent.conversation import Conversation, Reply
from smartdesk.agent.intents import Intent
from smartdesk.agent.nodes import AgentDeps
from smartdesk.agent.trace import TraceEvent, TraceRecorder
from smartdesk.api.main import create_app
from smartdesk.models import RetrievedChunk
from smartdesk.resilience import (
    OPENAI_ATTEMPTS,
    RetryAttempt,
    ServiceError,
    call_openai,
    openai_client,
    retry,
    retry_listener,
    simulated_outage,
)
from smartdesk.ticketing.email_map import EmailTicketMap
from smartdesk.ticketing.fake_adapter import FakeTicketing

_sdk_http = importlib.import_module(openai.DefaultHttpxClient.__mro__[1].__module__.split(".")[0])

_EMBEDDING = {
    "object": "list",
    "data": [{"object": "embedding", "index": 0, "embedding": [0.1, 0.2]}],
    "model": "text-embedding-3-small",
    "usage": {"prompt_tokens": 1, "total_tokens": 1},
}


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(resilience, "_sleep", lambda _seconds: None)


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Requests that reach the real HTTP transport, answered with an embedding, not sent."""
    requests: list[Any] = []

    def handle(_self: object, request: Any) -> Any:
        requests.append(request)
        return _sdk_http.Response(200, json=_EMBEDDING, request=request)

    monkeypatch.setattr(_sdk_http.HTTPTransport, "handle_request", handle)
    return requests


def _embed(client: openai.OpenAI) -> object:
    return client.embeddings.create(model="text-embedding-3-small", input=["hi"])


def _request() -> Any:
    return _sdk_http.Request("POST", "https://api.openai.com/v1/chat/completions")


# -- retry reports every failure ----------------------------------------------------------


def test_retry_tells_its_listener_about_every_failure_and_what_comes_next() -> None:
    heard: list[tuple[int, float | None]] = []

    def fail() -> None:
        raise TimeoutError("slow")

    with pytest.raises(TimeoutError):
        retry(
            fail,
            is_transient=lambda _e: True,
            sleep=lambda _s: None,
            on_failure=lambda n, _e, wait: heard.append((n, wait)),
        )
    assert heard == [(1, 0.5), (2, 1.0), (3, None)]

    heard.clear()
    with pytest.raises(TimeoutError):
        retry(fail, is_transient=lambda _e: False, on_failure=lambda n, _e, w: heard.append((n, w)))
    assert heard == [(1, None)]


# -- where requests go, and with what timeout ---------------------------------------------


def test_outside_a_drill_requests_go_to_openai_with_the_configured_timeout(
    sent: list[Any],
) -> None:
    _embed(openai_client("sk-test", timeout=15))
    assert sent[0].url.host == "api.openai.com"
    assert sent[0].extensions["timeout"]["read"] == 15
    assert sent[0].extensions["timeout"]["connect"] == 5


def test_a_turns_own_timeout_replaces_the_configured_one_for_that_turn_only(
    sent: list[Any],
) -> None:
    client = openai_client("sk-test", timeout=15)
    with simulated_outage(None, openai_timeout=2):
        _embed(client)
    _embed(client)
    assert sent[0].url.host == "api.openai.com"
    assert sent[0].extensions["timeout"] == {"connect": 2, "read": 2, "write": 2, "pool": 2}
    assert sent[1].extensions["timeout"]["read"] == 15


def test_the_slow_drill_sends_model_requests_to_a_local_address(sent: list[Any]) -> None:
    with simulated_outage("assistant_slow"):
        _embed(openai_client("sk-test"))
    assert (sent[0].url.scheme, sent[0].url.host) == ("http", "127.0.0.1")
    assert sent[0].url.path.endswith("/embeddings")


def test_a_nonpositive_turn_timeout_is_refused() -> None:
    with (
        pytest.raises(ValueError, match="openai_timeout"),
        simulated_outage(None, openai_timeout=0),
    ):
        pass


# -- a hung call, end to end --------------------------------------------------------------


def test_a_hung_model_call_waits_out_the_real_timeout_three_times_then_degrades() -> None:
    reports: list[RetryAttempt] = []
    client = openai_client("sk-test")
    with (
        simulated_outage("assistant_slow", openai_timeout=0.3),
        retry_listener(reports.append),
        pytest.raises(ServiceError) as caught,
    ):
        call_openai(lambda: _embed(client), part="embedder")

    assert caught.value.service == "assistant"
    assert isinstance(caught.value.__cause__, openai.APITimeoutError)
    assert [r.attempt for r in reports] == [1, 2, 3]
    assert {(r.part, r.attempts, r.error) for r in reports} == {
        ("embedder", OPENAI_ATTEMPTS, "timeout")
    }
    assert all(0.25 <= r.took < 2 for r in reports)  # the turn's 0.3 s, not the default 15 s
    assert [r.wait for r in reports] == [0.5, 1.0, None]
    assert reports[-1].elapsed >= reports[-1].took * 2


def test_a_terminal_error_is_reported_once_with_no_retry() -> None:
    reports: list[RetryAttempt] = []
    response = _sdk_http.Response(401, request=_request())

    def refused() -> None:
        raise openai.AuthenticationError("bad key", response=response, body=None)

    with retry_listener(reports.append), pytest.raises(ServiceError):
        call_openai(refused, part="answer")
    assert [(r.attempt, r.error, r.wait) for r in reports] == [(1, "http_401", None)]


def test_a_bug_is_not_reported_as_a_failed_attempt() -> None:
    reports: list[RetryAttempt] = []

    def broken() -> None:
        raise ValueError("a bug")

    with retry_listener(reports.append), pytest.raises(ValueError):
        call_openai(broken)
    assert reports == []


def test_each_failed_attempt_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    calls = 0

    def flaky() -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise openai.APITimeoutError(request=_request())
        return "ok"

    with caplog.at_level(logging.WARNING, logger="smartdesk.resilience"):
        assert call_openai(flaky, part="classifier") == "ok"
    [record] = caplog.records
    assert record.getMessage().startswith("OpenAI classifier attempt 1/3 failed (timeout) after ")
    assert record.getMessage().endswith("s; retrying in 0.5s")


# -- the turn's trace ---------------------------------------------------------------------


def test_record_retry_writes_one_trace_step_per_failed_attempt() -> None:
    recorder = TraceRecorder()
    recorder.record_retry(RetryAttempt("answer", 1, 3, "timeout", 15.0, 15.0, 0.5))
    recorder.record_retry(RetryAttempt("answer", 3, 3, "timeout", 15.0, 46.5, None))
    events = recorder.drain()
    assert [(e.component, e.action, e.ok) for e in events] == [
        ("assistant_model", "retry", True),
        ("assistant_model", "retry", True),
    ]
    assert events[0].detail == (
        "part=answer  attempt=1/3  error=timeout  took=15.0s  elapsed=15.0s  wait=0.5s"
    )
    assert events[1].detail.endswith("elapsed=46.5s  wait=-")


class _FlakyClassifier:
    """Times out once, then classifies the message as small talk."""

    def __init__(self) -> None:
        self.calls = 0

    def classify(self, message: str, history: list[tuple[str, str]]) -> Intent:
        def once_slow() -> Intent:
            self.calls += 1
            if self.calls == 1:
                raise openai.APITimeoutError(request=_request())
            return Intent.SMALLTALK

        return call_openai(once_slow, part="classifier")


class _Unused:
    def retrieve(self, question: str, k: int = 5) -> list[RetrievedChunk]:
        raise AssertionError("a greeting needs no search")

    def generate(self, question: str, chunks: list[RetrievedChunk]) -> str:
        raise AssertionError("a greeting needs no answer model")


def test_a_retry_during_a_turn_shows_in_its_trace_live_before_the_call_succeeds() -> None:
    deps = AgentDeps(
        retriever=_Unused(),
        answerer=_Unused(),
        port=FakeTicketing(),
        email_map=EmailTicketMap(":memory:"),
        classifier=_FlakyClassifier(),
    )
    live: list[TraceEvent] = []
    reply = Conversation(deps).send("hello", on_event=live.append)

    steps = [(e.action, e.detail.split("  took=")[0]) for e in reply.trace]
    assert steps[:2] == [
        ("retry", "part=classifier  attempt=1/3  error=timeout"),
        ("classify", "intent=smalltalk"),
    ]
    assert [e.action for e in live][:2] == ["retry", "classify"]


# -- the API applies a turn's timeout -----------------------------------------------------


class _EmbeddingTurn:
    """A conversation whose turn makes one real (intercepted) OpenAI request."""

    email = None

    def send(self, message: str, **_: object) -> Reply:
        _embed(openai_client("sk-test"))
        return Reply(text="done", route="answer")


def test_the_api_applies_a_turns_timeout_to_its_model_calls(sent: list[Any]) -> None:
    client = TestClient(create_app(_EmbeddingTurn))  # type: ignore[arg-type]
    client.post("/chat", json={"message": "hi", "openai_timeout": 3})
    with client.stream(
        "POST", "/chat/stream", json={"message": "hi", "openai_timeout": 4}
    ) as response:
        assert '"type": "reply"' in response.read().decode()
    client.post("/chat", json={"message": "hi"})

    assert [r.extensions["timeout"]["read"] for r in sent] == [
        3,
        4,
        resilience.OPENAI_TIMEOUT_SECONDS,
    ]


@pytest.mark.parametrize("seconds", [0, -1, 601])
def test_an_unusable_turn_timeout_is_refused(seconds: float) -> None:
    client = TestClient(create_app(_EmbeddingTurn))  # type: ignore[arg-type]
    response = client.post("/chat", json={"message": "hi", "openai_timeout": seconds})
    assert response.status_code == 422
