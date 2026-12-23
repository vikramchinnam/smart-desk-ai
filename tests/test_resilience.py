"""Behavior of the retry/degradation helpers (spec §10).

The retry *mechanics* (attempt counting, backoff, transient-vs-terminal) are driven through
``retry`` with an injected ``sleep`` so nothing actually waits. The two call-site wrappers
are tested for their job: translating an exhausted/terminal failure into a user-facing
``ServiceError`` while letting unrelated exceptions propagate. Transient classification is
tested on the predicates directly, so the wrapper tests can use terminal errors and stay
instant (no real backoff).
"""

import importlib
from collections.abc import Callable
from typing import Any
from urllib.error import HTTPError, URLError

import httpx
import openai
import pytest

from smartdesk.agent.answer import OpenAIAnswerer
from smartdesk.agent.drafter import OpenAITicketDrafter
from smartdesk.agent.intents import OpenAIIntentClassifier
from smartdesk.ingestion.embed import OpenAIEmbedder
from smartdesk.resilience import (
    OPENAI_TIMEOUT_SECONDS,
    ServiceError,
    call_jira,
    call_openai,
    jira_is_transient,
    openai_client,
    openai_is_transient,
    retry,
)

# The HTTP library underneath this OpenAI SDK version (httpx in 1.x, httpx2 later), so the
# mock transport below is the kind the SDK's client accepts.
_sdk_http = importlib.import_module(openai.DefaultHttpxClient.__mro__[1].__module__.split(".")[0])


class _Boom(RuntimeError):
    """A distinctive exception the tests can assert on."""


# --- retry: attempts, backoff, transient gating ----------------------------------------


def test_retry_returns_first_result_without_sleeping() -> None:
    slept: list[float] = []
    result = retry(lambda: 42, is_transient=lambda _e: True, sleep=slept.append)
    assert result == 42
    assert slept == []  # success on the first try never backs off


def test_retry_recovers_after_transient_failures() -> None:
    calls = {"n": 0}
    slept: list[float] = []

    def flaky() -> str:
        calls["n"] += 1
        if calls["n"] < 3:
            raise _Boom
        return "ok"

    result = retry(
        flaky, is_transient=lambda _e: True, attempts=3, base_delay=0.5, sleep=slept.append
    )
    assert result == "ok"
    assert calls["n"] == 3
    assert slept == [0.5, 1.0]  # exponential backoff between the three attempts


def test_retry_gives_up_after_attempts_and_reraises_last() -> None:
    calls = {"n": 0}

    def always_fails() -> None:
        calls["n"] += 1
        raise _Boom

    with pytest.raises(_Boom):
        retry(always_fails, is_transient=lambda _e: True, attempts=3, sleep=lambda _d: None)
    assert calls["n"] == 3  # exactly `attempts` tries, no more


def test_retry_does_not_retry_a_terminal_failure() -> None:
    calls = {"n": 0}

    def terminal() -> None:
        calls["n"] += 1
        raise _Boom

    with pytest.raises(_Boom):
        retry(terminal, is_transient=lambda _e: False, attempts=3, sleep=lambda _d: None)
    assert calls["n"] == 1  # the predicate rejected a retry, so it failed immediately


def test_retry_rejects_nonpositive_attempts() -> None:
    with pytest.raises(ValueError):
        retry(lambda: None, is_transient=lambda _e: True, attempts=0)


# --- transient classification ----------------------------------------------------------


def test_openai_transient_for_timeouts_and_5xx() -> None:
    request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    assert openai_is_transient(openai.APITimeoutError(request=request)) is True

    class _ServerError(Exception):
        status_code = 503

    assert openai_is_transient(_ServerError()) is True


def test_openai_terminal_for_client_errors_and_unrelated() -> None:
    class _BadRequest(Exception):
        status_code = 400

    assert openai_is_transient(_BadRequest()) is False
    assert openai_is_transient(ValueError("a bug")) is False


def test_jira_transient_for_connection_timeout_429_and_5xx() -> None:
    assert jira_is_transient(URLError("connection refused")) is True
    assert jira_is_transient(TimeoutError()) is True
    assert jira_is_transient(HTTPError("http://x", 429, "Too Many", {}, None)) is True
    assert jira_is_transient(HTTPError("http://x", 503, "Unavailable", {}, None)) is True


def test_jira_terminal_for_4xx() -> None:
    assert jira_is_transient(HTTPError("http://x", 403, "Forbidden", {}, None)) is False


# --- call_openai / call_jira: translation to a polite ServiceError ---------------------


class _StubAPIError(openai.APIError):
    """A minimal ``openai.APIError`` that skips the heavy real constructor."""

    def __init__(self) -> None:
        pass  # an APIError instance is all call_openai needs to see


def test_call_openai_translates_api_error_to_service_error() -> None:
    def boom() -> None:
        raise _StubAPIError

    with pytest.raises(ServiceError) as exc:
        call_openai(boom)
    assert exc.value.service == "assistant"
    assert "try again" in exc.value.user_message.lower()
    assert isinstance(exc.value.__cause__, openai.APIError)  # technical cause preserved


def test_call_openai_lets_unrelated_errors_propagate() -> None:
    def bug() -> None:
        raise _Boom

    with pytest.raises(_Boom):  # a real bug is not masked as a service outage
        call_openai(bug)


def test_call_jira_translates_http_error_to_service_error() -> None:
    def forbidden() -> None:
        raise HTTPError("https://x.atlassian.net", 403, "Forbidden", {}, None)

    with pytest.raises(ServiceError) as exc:
        call_jira(forbidden)
    assert exc.value.service == "ticketing"


def test_call_jira_translates_malformed_response_to_service_error() -> None:
    def missing_key() -> str:
        response: dict[str, str] = {}
        return response["key"]  # a 200 with an unexpected body still degrades politely

    with pytest.raises(ServiceError) as exc:
        call_jira(missing_key)
    assert exc.value.service == "ticketing"


def test_call_jira_lets_unrelated_errors_propagate() -> None:
    def bug() -> None:
        raise _Boom

    with pytest.raises(_Boom):
        call_jira(bug)


# --- openai_client: one retry layer, a bounded timeout -----------------------------------


def test_openai_client_turns_off_sdk_retries_and_bounds_the_timeout() -> None:
    client = openai_client("sk-test", timeout=12.0)
    assert client.max_retries == 0  # retry() is the only retry layer
    assert isinstance(client.timeout, openai.Timeout)
    assert (client.timeout.read, client.timeout.connect) == (12.0, 5.0)


def test_openai_client_default_timeout_fits_the_consoles_wait() -> None:
    client = openai_client("sk-test")
    assert isinstance(client.timeout, openai.Timeout)
    assert client.timeout.read == OPENAI_TIMEOUT_SECONDS
    # Three attempts plus backoff (0.5 + 1.0 s) must give up before the console's 60 s read.
    assert 3 * OPENAI_TIMEOUT_SECONDS + 1.5 < 60


def test_a_short_timeout_also_caps_the_connect_timeout() -> None:
    client = openai_client("sk-test", timeout=2.0)
    assert isinstance(client.timeout, openai.Timeout)
    assert client.timeout.connect == 2.0


@pytest.mark.parametrize(
    "adapter", [OpenAIAnswerer, OpenAITicketDrafter, OpenAIIntentClassifier, OpenAIEmbedder]
)
def test_every_openai_adapter_uses_the_bounded_client(adapter: type) -> None:
    client = adapter("sk-test", timeout=7.0)._client
    assert client.max_retries == 0
    assert client.timeout.read == 7.0


def _counting_client(handler: Any) -> openai.OpenAI:
    """A bounded client whose requests all go to ``handler`` (a mock transport)."""
    transport = _sdk_http.MockTransport(handler)
    return openai_client("sk-test", http_client=openai.DefaultHttpxClient(transport=transport))


def _embed(client: openai.OpenAI) -> object:
    return client.embeddings.create(model="text-embedding-3-small", input=["hi"])


def _unavailable(request: Any) -> Any:
    return _sdk_http.Response(503, request=request)


def _hangs(request: Any) -> Any:
    raise _sdk_http.ReadTimeout("slow", request=request)


@pytest.mark.parametrize(
    ("failure", "expected"),
    [(_unavailable, openai.InternalServerError), (_hangs, openai.APITimeoutError)],
    ids=["5xx", "timeout"],
)
def test_a_failing_openai_call_is_sent_exactly_three_times(
    failure: Callable[[Any], Any], expected: type[Exception]
) -> None:
    """Over a real client: our three attempts, not three times the SDK's own three."""
    requests: list[Any] = []

    def handler(request: Any) -> Any:
        requests.append(request)
        return failure(request)

    client = _counting_client(handler)
    with pytest.raises(expected):
        retry(lambda: _embed(client), is_transient=openai_is_transient, sleep=lambda _s: None)
    assert len(requests) == 3


def test_a_terminal_openai_error_is_sent_once() -> None:
    requests: list[Any] = []

    def handler(request: Any) -> Any:
        requests.append(request)
        return _sdk_http.Response(401, request=request, json={"error": {"message": "bad key"}})

    client = _counting_client(handler)
    with pytest.raises(openai.AuthenticationError):
        retry(lambda: _embed(client), is_transient=openai_is_transient, sleep=lambda _s: None)
    assert len(requests) == 1
