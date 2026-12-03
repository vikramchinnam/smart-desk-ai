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
"""

import time
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")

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
) -> T:
    """Call ``operation``, retrying *transient* failures with exponential backoff.

    Retries only while ``is_transient`` returns True, up to ``attempts`` total tries,
    sleeping ``base_delay * 2 ** (try - 1)`` seconds between them. A failure the predicate
    rejects — or the final attempt's failure — is re-raised unchanged for the caller to
    classify. ``sleep`` is injected so tests drive the backoff without waiting.
    """
    if attempts < 1:
        raise ValueError(f"attempts must be >= 1, got {attempts}")
    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except Exception as exc:  # noqa: BLE001 — re-raised below; the predicate gates retry
            if attempt == attempts or not is_transient(exc):
                raise
            sleep(base_delay * 2 ** (attempt - 1))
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


def jira_is_transient(exc: BaseException) -> bool:
    """True for Jira/HTTP failures worth retrying: connection errors, timeouts, 429/5xx."""
    from urllib.error import HTTPError, URLError

    if isinstance(exc, HTTPError):  # a subclass of URLError, so check it first
        return exc.code == 429 or exc.code >= 500
    return isinstance(exc, URLError | TimeoutError)


def call_openai(operation: Callable[[], T]) -> T:
    """Run an OpenAI call with retry, surfacing an exhausted/terminal failure politely.

    Only OpenAI's own error hierarchy (``openai.APIError`` and its connection/timeout
    subclasses) is converted to a :class:`ServiceError`; anything else propagates so real
    bugs are not masked as a service outage.
    """
    import openai

    try:
        return retry(operation, is_transient=openai_is_transient)
    except openai.APIError as exc:
        raise ServiceError(_ASSISTANT_DOWN, service="assistant") from exc


def call_jira(operation: Callable[[], T]) -> T:
    """Run a Jira call with retry, surfacing an exhausted/terminal failure politely.

    Network-level failures (``urllib`` ``URLError``/``HTTPError``, timeouts) and a
    malformed response (``KeyError``/``ValueError`` while reading the JSON body) are
    converted to a :class:`ServiceError`; other exceptions propagate unchanged.
    """
    from urllib.error import URLError

    try:
        return retry(operation, is_transient=jira_is_transient)
    except (URLError, TimeoutError, KeyError, ValueError) as exc:
        raise ServiceError(_TICKETING_DOWN, service="ticketing") from exc
