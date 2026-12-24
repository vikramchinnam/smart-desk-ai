"""Resilience helpers: retry transient failures, degrade the rest politely (spec §10).

External calls — the OpenAI chat/embeddings API and the Jira REST API — fail in two
shapes. A *transient* failure (a timeout, a dropped connection, a 429 rate-limit, a 5xx)
often clears on a short retry. A *terminal* failure (bad credentials, a malformed request)
will not. This module retries the first kind with exponential backoff and, when retries are
exhausted or a failure is terminal, raises a :class:`ServiceError` whose message is safe to
show an employee — so a backend outage becomes a polite "try again shortly" rather than a
stack trace surfacing in the chat or on the command line.

The two call-site wrappers, :func:`call_openai` and :func:`call_jira`, are the seam the
adapters use: they own the retry policy and the user-facing wording in one place, so every
OpenAI or Jira call degrades identically no matter which flow triggered it.

**Outage drills.** :func:`simulated_outage` makes one backend look unreachable for the calls
made inside it, so the degradation paths can be shown on demand (the console's *Simulate an
outage* switch). The wrappers raise the same :class:`ServiceError` a real outage would, so
everything above them runs its real handling; nothing below them is called. It is scoped to
the current context (one request's turn), so other sessions are unaffected.

**Timeout drills.** The ``assistant_slow`` drill is different: it does not short-circuit. The
turn's real OpenAI requests are sent to a local address that accepts the connection and
never answers, so each one waits out the real timeout and :func:`retry` really runs. A turn
can also set its own OpenAI timeout (``openai_timeout``), to watch that happen in seconds
rather than the configured default. Both act in :func:`openai_client`'s HTTP transport, below
the SDK, and only in the current context. Every failed attempt is reported to the turn's
:func:`retry_listener` (the console shows it as a trace step) and logged.
"""

import importlib
import logging
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, TypeVar

if TYPE_CHECKING:
    from openai import OpenAI

T = TypeVar("T")

OPENAI_TIMEOUT_SECONDS = 15.0
"""Default per-request timeout for OpenAI calls (``OPENAI_TIMEOUT_SECONDS``). With
:func:`retry`'s three attempts and backoff, a call that keeps hanging gives up in about 46 s,
inside the console's 60 s wait for the next streamed line."""

_OPENAI_CONNECT_TIMEOUT = 5.0

OPENAI_ATTEMPTS = 3
"""How many times :func:`call_openai` tries a call before giving up."""

_log = logging.getLogger(__name__)


def _sleep(seconds: float) -> None:
    """The wrappers' backoff pause, looked up at call time so tests can skip the wait."""
    time.sleep(seconds)


# User-facing wording for an exhausted/terminal backend failure. Deliberately free of
# internal detail (no URLs, no status codes); the technical cause is preserved on the
# raised error's ``__cause__`` for logs.
_ASSISTANT_DOWN = (
    "I'm having trouble reaching the assistant service right now, so I can't answer that "
    "this moment. Please try again shortly."
)
_TICKETING_DOWN = (
    "I'm having trouble reaching the ticketing system right now, so I couldn't complete "
    "that. Please try again shortly."
)


Outage = Literal["assistant", "answer", "drafter", "ticketing", "assistant_slow"]
"""What an outage drill takes down: every model call (``assistant``), only the answer model
(``answer``), only the ticket drafter (``drafter``), or the ticketing system (``ticketing``).
``assistant_slow`` sends every model call to an address that never answers, so the real
timeout and retries run."""

SLOW_ASSISTANT: Outage = "assistant_slow"

_SIMULATED: ContextVar[str | None] = ContextVar("smartdesk_simulated_outage", default=None)
_OPENAI_TIMEOUT: ContextVar[float | None] = ContextVar("smartdesk_openai_timeout", default=None)


class SimulatedOutageError(ConnectionError):
    """The technical cause chained under a drill's :class:`ServiceError`, for the logs."""


@contextmanager
def simulated_outage(outage: str | None, *, openai_timeout: float | None = None) -> Iterator[None]:
    """Within this block, calls to ``outage``'s backend fail as if it were unreachable.

    ``None`` simulates nothing. ``openai_timeout`` replaces the configured per-request OpenAI
    timeout (None keeps it). The settings are per context, so only this turn is affected.
    """
    if openai_timeout is not None and openai_timeout <= 0:
        raise ValueError(f"openai_timeout must be > 0, got {openai_timeout}")
    token = _SIMULATED.set(outage)
    timeout_token = _OPENAI_TIMEOUT.set(openai_timeout)
    try:
        yield
    finally:
        _OPENAI_TIMEOUT.reset(timeout_token)
        _SIMULATED.reset(token)


@dataclass(frozen=True)
class RetryAttempt:
    """One failed try of an OpenAI call, as reported to a :func:`retry_listener`.

    ``wait`` is the pause before the next try, or None when this failure ends the call (the
    last attempt, or an error not worth retrying). ``took`` is this try's own duration and
    ``elapsed`` the time since the first try started, both in seconds.
    """

    part: str
    attempt: int
    attempts: int
    error: str
    took: float
    elapsed: float
    wait: float | None


_RETRY_LISTENER: ContextVar[Callable[[RetryAttempt], None] | None] = ContextVar(
    "smartdesk_retry_listener", default=None
)


@contextmanager
def retry_listener(listener: Callable[[RetryAttempt], None] | None) -> Iterator[None]:
    """Within this block, hand every failed OpenAI attempt to ``listener``."""
    token = _RETRY_LISTENER.set(listener)
    try:
        yield
    finally:
        _RETRY_LISTENER.reset(token)


def _drill(part: str, service: str, message: str) -> None:
    """Fail now, as an exhausted retry would, if a drill has this call's backend down."""
    outage = _SIMULATED.get()
    if outage is not None and outage in (part, service):
        raise ServiceError(message, service=service) from SimulatedOutageError(
            f"simulated {outage} outage"
        )


class ServiceError(RuntimeError):
    """A backend call that could not be completed, with an employee-facing explanation.

    ``user_message`` is phrased for display (no internal detail); ``service`` names the
    backend that failed (``"assistant"`` or ``"ticketing"``) for logging/branching. The
    originating technical error is chained as ``__cause__``.
    """

    def __init__(self, user_message: str, *, service: str) -> None:
        super().__init__(user_message)
        self.user_message = user_message
        self.service = service


def retry(
    operation: Callable[[], T],
    *,
    is_transient: Callable[[BaseException], bool],
    attempts: int = 3,
    base_delay: float = 0.5,
    sleep: Callable[[float], None] = time.sleep,
    on_failure: Callable[[int, BaseException, float | None], None] | None = None,
) -> T:
    """Call ``operation``, retrying *transient* failures with exponential backoff.

    Retries only while ``is_transient`` returns True, up to ``attempts`` total tries,
    sleeping ``base_delay * 2 ** (try - 1)`` seconds between them. A failure the predicate
    rejects — or the final attempt's failure — is re-raised unchanged for the caller to
    classify. ``sleep`` is injected so tests drive the backoff without waiting.
    ``on_failure(attempt, error, wait)`` hears of every failure first; ``wait`` is None when
    the failure is re-raised rather than retried.
    """
    if attempts < 1:
        raise ValueError(f"attempts must be >= 1, got {attempts}")
    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except Exception as exc:  # noqa: BLE001 — re-raised below; the predicate gates retry
            final = attempt == attempts or not is_transient(exc)
            wait = None if final else base_delay * 2 ** (attempt - 1)
            if on_failure is not None:
                on_failure(attempt, exc, wait)
            if wait is None:
                raise
            sleep(wait)
    raise AssertionError("unreachable: the final attempt always returns or raises")


def openai_is_transient(exc: BaseException) -> bool:
    """True for OpenAI failures worth retrying: timeouts, connection drops, 429/5xx."""
    try:
        import openai
    except ImportError:  # pragma: no cover — openai is a core dependency
        return False
    if isinstance(
        exc,
        openai.APITimeoutError
        | openai.APIConnectionError
        | openai.RateLimitError
        | openai.InternalServerError,
    ):
        return True
    status = getattr(exc, "status_code", None)
    return isinstance(status, int) and status >= 500


def openai_client(
    api_key: str,
    *,
    timeout: float = OPENAI_TIMEOUT_SECONDS,
    http_client: Any = None,
) -> "OpenAI":
    """An OpenAI client whose failures reach :func:`call_openai` promptly and only once.

    The SDK's defaults would undo this module's policy: a 600 s timeout lets one hung request
    block a turn for ten minutes, and its own two retries run *underneath* :func:`retry`'s
    three attempts, so one call could be tried nine times. Here every request has ``timeout``
    seconds (5 s to connect), and ``max_retries=0`` leaves retrying to :func:`retry` alone.
    ``openai.Timeout`` is the SDK's own type, whichever HTTP library this SDK version is
    built on.

    Without ``http_client`` the client's transport carries out the timeout drills (see the
    module docstring); ``http_client`` lets tests put a mock transport underneath instead.
    """
    import openai
    from openai import OpenAI, Timeout

    if http_client is None:
        http_client = openai.DefaultHttpxClient(transport=_drill_transport())
    return OpenAI(
        api_key=api_key,
        timeout=Timeout(timeout, connect=min(timeout, _OPENAI_CONNECT_TIMEOUT)),
        max_retries=0,
        http_client=http_client,
    )


def _sdk_http() -> Any:
    """The HTTP library this OpenAI SDK is built on (``httpx``, or ``httpx2`` in newer ones)."""
    import openai

    base = openai.DefaultHttpxClient.__mro__[1]
    return importlib.import_module(base.__module__.split(".")[0])


def _timeout_extension(seconds: float) -> dict[str, float]:
    """A request's ``timeout`` extension, as the HTTP library reads it."""
    connect = min(seconds, _OPENAI_CONNECT_TIMEOUT)
    return {"connect": connect, "read": seconds, "write": seconds, "pool": seconds}


def _drill_transport() -> Any:
    """An HTTP transport that applies this context's timeout drills, then sends for real."""
    http = _sdk_http()

    class DrillTransport(http.BaseTransport):  # type: ignore[misc, name-defined]
        def __init__(self) -> None:
            self._inner = http.HTTPTransport()

        def handle_request(self, request: Any) -> Any:
            seconds = _OPENAI_TIMEOUT.get()
            if seconds is not None:
                request.extensions["timeout"] = _timeout_extension(seconds)
            if _SIMULATED.get() == SLOW_ASSISTANT:
                request.url = request.url.copy_with(
                    scheme="http", host="127.0.0.1", port=_black_hole_port()
                )
            return self._inner.handle_request(request)

        def close(self) -> None:
            self._inner.close()

    return DrillTransport()


_black_hole: socket.socket | None = None
_black_hole_lock = threading.Lock()


def _black_hole_port() -> int:
    """The port of a local listener that accepts connections and never answers.

    Started on first use and kept for the life of the process. Each connection is read
    until the client gives up and closes it, so the client's own read timeout is what ends
    the request, exactly as with a hung server.
    """
    global _black_hole
    with _black_hole_lock:
        if _black_hole is None:
            listener = socket.create_server(("127.0.0.1", 0))
            threading.Thread(
                target=_swallow_connections, args=(listener,), daemon=True, name="black-hole"
            ).start()
            _black_hole = listener
        port: int = _black_hole.getsockname()[1]
        return port


def _swallow_connections(listener: socket.socket) -> None:
    while True:
        conn, _ = listener.accept()
        threading.Thread(target=_drain, args=(conn,), daemon=True).start()


def _drain(conn: socket.socket) -> None:
    with conn:
        try:
            while conn.recv(4096):
                pass
        except OSError:
            pass


def jira_is_transient(exc: BaseException) -> bool:
    """True for Jira/HTTP failures worth retrying: connection errors, timeouts, 429/5xx."""
    from urllib.error import HTTPError, URLError

    if isinstance(exc, HTTPError):  # a subclass of URLError, so check it first
        return exc.code == 429 or exc.code >= 500
    return isinstance(exc, URLError | TimeoutError)


def call_openai(operation: Callable[[], T], *, part: str = "assistant") -> T:
    """Run an OpenAI call with retry, surfacing an exhausted/terminal failure politely.

    ``part`` names what the call is for (``answer``, ``drafter``, ``classifier``, …) so an
    outage drill can take down one part of the assistant on its own.

    Only OpenAI's own error hierarchy (``openai.APIError`` and its connection/timeout
    subclasses) is converted to a :class:`ServiceError`; anything else propagates so real
    bugs are not masked as a service outage.
    """
    import openai

    _drill(part, "assistant", _ASSISTANT_DOWN)
    started = time.monotonic()
    attempt_started = started

    def attempt() -> T:
        nonlocal attempt_started
        attempt_started = time.monotonic()
        return operation()

    def failed(number: int, exc: BaseException, wait: float | None) -> None:
        if not isinstance(exc, openai.APIError):
            return  # a bug, not an outage: it propagates unreported
        now = time.monotonic()
        _report(
            RetryAttempt(
                part=part,
                attempt=number,
                attempts=OPENAI_ATTEMPTS,
                error=_error_name(exc),
                took=now - attempt_started,
                elapsed=now - started,
                wait=wait,
            )
        )

    try:
        return retry(
            attempt,
            is_transient=openai_is_transient,
            attempts=OPENAI_ATTEMPTS,
            sleep=lambda seconds: _sleep(seconds),
            on_failure=failed,
        )
    except openai.APIError as exc:
        raise ServiceError(_ASSISTANT_DOWN, service="assistant") from exc


def _error_name(exc: BaseException) -> str:
    """A short name for a failed OpenAI request: ``timeout``, ``connection`` or ``http_<code>``."""
    import openai

    if isinstance(exc, openai.APITimeoutError):  # a subclass of APIConnectionError
        return "timeout"
    if isinstance(exc, openai.APIConnectionError):
        return "connection"
    status = getattr(exc, "status_code", None)
    return f"http_{status}" if isinstance(status, int) else type(exc).__name__


def _report(attempt: RetryAttempt) -> None:
    """Log a failed attempt and hand it to this context's :func:`retry_listener`, if any."""
    then = "giving up" if attempt.wait is None else f"retrying in {attempt.wait:.1f}s"
    _log.warning(
        "OpenAI %s attempt %d/%d failed (%s) after %.1fs; %s",
        attempt.part,
        attempt.attempt,
        attempt.attempts,
        attempt.error,
        attempt.took,
        then,
    )
    listener = _RETRY_LISTENER.get()
    if listener is not None:
        listener(attempt)


def call_jira(operation: Callable[[], T]) -> T:
    """Run a Jira call with retry, surfacing an exhausted/terminal failure politely.

    Network-level failures (``urllib`` ``URLError``/``HTTPError``, timeouts) and a
    malformed response (``KeyError``/``ValueError`` while reading the JSON body) are
    converted to a :class:`ServiceError`; other exceptions propagate unchanged.
    """
    from urllib.error import URLError

    _drill("ticketing", "ticketing", _TICKETING_DOWN)
    try:
        return retry(operation, is_transient=jira_is_transient)
    except (URLError, TimeoutError, KeyError, ValueError) as exc:
        raise ServiceError(_TICKETING_DOWN, service="ticketing") from exc
