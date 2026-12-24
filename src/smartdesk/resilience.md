# `resilience.py`

## Responsibility

Make external calls (OpenAI, Jira) fail gracefully (spec §10, T14). Retry *transient*
failures (timeouts, dropped connections, 429, 5xx) with exponential backoff; turn an
exhausted or *terminal* failure (bad credentials, malformed request/response) into a
`ServiceError` whose message is safe to show an employee — so a backend outage becomes a
polite "try again shortly" rather than a stack trace in the chat or on the CLI.

## Public interface (the seam)

- `ServiceError(user_message, *, service)` — a backend call that could not be completed;
  `user_message` is display-safe, `service` is `"assistant"` or `"ticketing"`, and the
  technical cause is chained as `__cause__`.
- `retry(operation, *, is_transient, attempts=3, base_delay=0.5, sleep=time.sleep,
  on_failure=None)` — re-run `operation`, retrying only while `is_transient` returns True;
  `sleep` is injected so tests don't wait. `on_failure(attempt, error, wait)` hears of every
  failure, with `wait=None` when it is re-raised instead of retried.
- `openai_client(api_key, *, timeout=15.0)`: the OpenAI client every adapter uses. Each
  request gets `timeout` seconds (5 s to connect), and the SDK's own retries are off
  (`max_retries=0`). Its HTTP transport carries out the timeout drills below.
- `retry_listener(listener)` — within the block, every failed OpenAI attempt is handed to
  `listener` as a `RetryAttempt(part, attempt, attempts, error, took, elapsed, wait)`. Each
  one is also logged as a warning (`OpenAI answer attempt 1/3 failed (timeout) after 15.0s;
  retrying in 0.5s`).
- `call_openai(operation)` / `call_jira(operation)` — the call-site wrappers the adapters
  use: they own the retry policy and the user-facing wording, converting the backend's own
  error types to a `ServiceError` and letting anything else propagate.

## Why it's shaped this way

- **One policy, one place.** Every OpenAI/Jira call degrades identically regardless of the
  flow that triggered it, because the wrappers — not each adapter — own retry + wording.
- **One retry layer, bounded in time.** The SDK's defaults would quietly undo the policy
  here: a 600 s timeout lets one hung request block a turn for ten minutes, and its two
  built-in retries run *underneath* `retry`'s three attempts, so one failing call was sent
  nine times. `openai_client` sets a 15 s timeout (`OPENAI_TIMEOUT_SECONDS`) and
  `max_retries=0`, so a call is sent at most three times and a hung one gives up in about
  46 s (3 × 15 s plus 1.5 s backoff), inside the console's 60 s wait for the next streamed
  line.
- **Bugs aren't masked as outages.** `call_openai` converts only `openai.APIError` (and its
  connection/timeout subclasses); `call_jira` converts only `urllib` network errors,
  timeouts, and malformed-response `KeyError`/`ValueError`. Any other exception propagates.
- **Degradation is handled at the boundary, not here.** `Conversation.send` catches
  `ServiceError` and returns a polite reply without advancing session state (so the employee
  can simply retry the same turn); the CLI commands catch it and exit non-zero with the
  message. This module only decides *what* a failed call becomes.

## Outage drills (demoing degradation)

`simulated_outage(outage)` is a context manager that makes one backend look unreachable for
the calls made inside it. `outage` is one of:

| `outage` | What fails |
|---|---|
| `assistant` | every OpenAI call (`call_openai`, any `part`) |
| `answer` | only the answer model (`part="answer"`) |
| `drafter` | only the ticket drafter (`part="drafter"`) |
| `ticketing` | every Jira call (`call_jira`) |
| `assistant_slow` | nothing short-circuits: see *Timeout drills* below |

A drilled call raises the same `ServiceError` an exhausted retry would, chained to a
`SimulatedOutageError` for the logs, without calling the backend. Everything above the
wrappers therefore runs its **real** degradation handling. The setting lives in a
`ContextVar`, so it covers one request's turn and no other session. The API takes it as the
`simulate_outage` request field, and the console sets it from **Resilience drills → Simulate an
outage**.

## Timeout drills (demoing the timeout and retries)

An outage drill never sends a request, so it can't show the timeout or the retries. These
drills act in `openai_client`'s HTTP transport instead, below the SDK, so the real client,
the real timeout and the real `retry` all run:

- **`simulated_outage("assistant_slow")`** sends the context's OpenAI requests to a local
  listener (started on first use) that accepts the connection and never answers. Each
  request waits out its read timeout, the SDK raises `APITimeoutError`, and `call_openai`
  tries three times before the polite `ServiceError`.
- **`simulated_outage(outage, openai_timeout=3)`** replaces the configured per-request
  timeout for the context's OpenAI requests (5 s to connect at most), with or without an
  outage. With the slow drill it gives up in about 10.5 s instead of 46 s.

Both live in `ContextVar`s like the outage drills, so they cover one turn and no other
session. The API takes the timeout as the `openai_timeout` request field (`0 < value <=
600`); the console sets both from **Resilience drills**.

## How to use

```python
from smartdesk.resilience import call_openai, call_jira

response = call_openai(lambda: client.chat.completions.create(...))
ticket = call_jira(lambda: self._post(url, body, auth))
answer = call_openai(lambda: ..., part="answer")  # a drill can target this part alone

with simulated_outage("ticketing"):
    conversation.send("What's the status of my tickets?")  # the polite Jira-down reply
```

## How it's verified

[`tests/test_resilience.py`](../../tests/test_resilience.md) — backoff/attempt counting and
transient-vs-terminal classification (injected `sleep`), and the `ServiceError` translation
for both wrappers. Degradation at the boundaries is covered by
[`tests/test_graph.py`](../../tests/test_graph.md) and
[`tests/test_cli.py`](../../tests/test_cli.md). Drills are covered by
[`tests/test_outage_drill.py`](../../tests/test_outage_drill.md) and
[`tests/test_timeout_drill.py`](../../tests/test_timeout_drill.md).
