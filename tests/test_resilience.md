# `test_resilience.py`

**Seam under test:** [`resilience.py`](../src/smartdesk/resilience.md) — the retry +
graceful-degradation helpers behind every OpenAI and Jira call (spec §10, T14).

## Why we need these tests

The **rubric-E/F robustness guarantee**: a backend outage must become a polite "try again
shortly", never a stack trace. These tests pin the three pieces of that promise — that
`retry` backs off and gives up correctly, that transient failures are told apart from
terminal ones, and that the call-site wrappers translate an exhausted/terminal failure into
a user-facing `ServiceError` while letting real bugs propagate. Everything runs instantly:
the backoff is driven with an **injected `sleep`**, and the wrapper tests use terminal
errors so no real waiting happens.

| Test | Why it exists / what it catches |
|---|---|
| `test_retry_returns_first_result_without_sleeping` | the happy path never backs off. |
| `test_retry_recovers_after_transient_failures` | retries a flaky op and returns its eventual success, with exponential backoff (`0.5, 1.0`). |
| `test_retry_gives_up_after_attempts_and_reraises_last` | exactly `attempts` tries, then the last error is re-raised. |
| `test_retry_does_not_retry_a_terminal_failure` | a non-transient error fails immediately — no pointless retries. |
| `test_retry_rejects_nonpositive_attempts` | guards an obviously wrong `attempts`. |
| `test_openai_transient_for_timeouts_and_5xx` | OpenAI timeouts and 5xx are retryable. |
| `test_openai_terminal_for_client_errors_and_unrelated` | 4xx and non-OpenAI exceptions are **not** retried. |
| `test_jira_transient_for_connection_timeout_429_and_5xx` | Jira connection errors, timeouts, 429, and 5xx are retryable. |
| `test_jira_terminal_for_4xx` | a Jira 4xx is terminal. |
| `test_call_openai_translates_api_error_to_service_error` | an exhausted OpenAI failure becomes a `ServiceError(service="assistant")` with the cause chained. |
| `test_call_openai_lets_unrelated_errors_propagate` | a real bug is **not** masked as a service outage. |
| `test_call_jira_translates_http_error_to_service_error` | an exhausted Jira failure becomes a `ServiceError(service="ticketing")`. |
| `test_call_jira_translates_malformed_response_to_service_error` | a 200 with an unexpected body degrades politely, not as a `KeyError`. |
| `test_call_jira_lets_unrelated_errors_propagate` | a real bug propagates from the Jira path too. |
| `test_openai_client_turns_off_sdk_retries_and_bounds_the_timeout` | the client has `max_retries=0` and the given timeout (5 s connect), so `retry` is the only retry layer. |
| `test_openai_client_default_timeout_fits_the_consoles_wait` | 3 × the default timeout plus backoff stays under the console's 60 s read. |
| `test_a_short_timeout_also_caps_the_connect_timeout` | a timeout under 5 s isn't outlived by the connect timeout. |
| `test_every_openai_adapter_uses_the_bounded_client` | the answerer, drafter, classifier and embedder all build their client through `openai_client`. |
| `test_a_failing_openai_call_is_sent_exactly_three_times` | over a real client and a mock transport, a 5xx or a timeout is sent 3 times, not 9 (the SDK's retries underneath ours). |
| `test_a_terminal_openai_error_is_sent_once` | a 401 is sent once: neither layer retries it. |

Degradation at the boundaries — `Conversation.send` returning a polite reply and the CLI
exiting non-zero — is covered in [`test_graph.py`](test_graph.md) and
[`test_cli.py`](test_cli.md).

## How to run

```bash
uv run pytest tests/test_resilience.py -v
```
