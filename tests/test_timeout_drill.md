# `test_timeout_drill.py`

**Seam under test:** the timeout drills in `resilience` (the `assistant_slow` drill, the
per-turn `openai_timeout`, `retry_listener`), `TraceRecorder.record_retry`, and the API's
`openai_timeout` request field.

## Why we need these tests

The outage drills short-circuit before any request, so they can't prove the OpenAI timeout
and retries work. These tests send real requests through the real client and transport.
Most replace the real HTTP transport with one that records each request, to check where it
went and with what timeout. One sends real requests to the local black hole and waits out a
0.3 s timeout three times. The backoff pause is skipped throughout.

| Test | Why it exists / what it catches |
|---|---|
| `test_retry_tells_its_listener_about_every_failure_and_what_comes_next` | `on_failure` hears every failure with the wait before the next try, and `None` when retry gives up. |
| `test_outside_a_drill_requests_go_to_openai_with_the_configured_timeout` | The drill transport changes nothing when no drill is on. |
| `test_a_turns_own_timeout_replaces_the_configured_one_for_that_turn_only` | `openai_timeout` sets the request's timeout, and doesn't leak past its block. |
| `test_the_slow_drill_sends_model_requests_to_a_local_address` | `assistant_slow` redirects model requests away from OpenAI. |
| `test_a_nonpositive_turn_timeout_is_refused` | A zero timeout can't be set. |
| `test_a_hung_model_call_waits_out_the_real_timeout_three_times_then_degrades` | End to end: three real read timeouts at the turn's 0.3 s, reported in order, then the polite `ServiceError`. |
| `test_a_terminal_error_is_reported_once_with_no_retry` | A 401 is reported once as `http_401`, with no retry. |
| `test_a_bug_is_not_reported_as_a_failed_attempt` | Only OpenAI errors are reported; a bug propagates unreported. |
| `test_each_failed_attempt_is_logged` | Every failed attempt is a warning in the backend log. |
| `test_record_retry_writes_one_trace_step_per_failed_attempt` | The trace step's detail format, which the console parses. |
| `test_a_retry_during_a_turn_shows_in_its_trace_live_before_the_call_succeeds` | Through `Conversation.send`: the retry step is streamed before the classifier's own step. |
| `test_the_api_applies_a_turns_timeout_to_its_model_calls` | `/chat` and `/chat/stream` (its own thread) apply `openai_timeout`; the next turn without it uses the default. |
| `test_an_unusable_turn_timeout_is_refused` | 0, negative and over-600 values get 422. |

## How to run

```bash
uv run pytest tests/test_timeout_drill.py -v
```
