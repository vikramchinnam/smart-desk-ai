"""Behavior of the retry/degradation helpers (spec §10).

The retry *mechanics* (attempt counting, backoff, transient-vs-terminal) are driven through
``retry`` with an injected ``sleep`` so nothing actually waits. The two call-site wrappers
are tested for their job: translating an exhausted/terminal failure into a user-facing
``ServiceError`` while letting unrelated exceptions propagate. Transient classification is
tested on the predicates directly, so the wrapper tests can use terminal errors and stay
instant (no real backoff).
"""

from urllib.error import HTTPError, URLError

import httpx
import openai
import pytest

from smartdesk.resilience import (
    ServiceError,
    call_jira,
    call_openai,
    jira_is_transient,
    openai_is_transient,
    retry,
)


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
