# `test_outage_drill.py`

**Seam under test:** outage drills, `resilience.simulated_outage` plus the API's
`simulate_outage` request field, and the `POST /cache/clear` endpoint. Offline: fake
conversations that read "Jira" through the real `call_jira` wrapper.

## Why we need these tests

Drills exist to show graceful degradation live. These prove a drill fails only the service
it names and only for the turn it's sent with. They also prove it raises the same
`ServiceError` a real outage would, and never calls the real backend.

| Test | Why it exists / what it catches |
|---|---|
| `test_a_jira_drill_fails_jira_calls_politely_without_calling_jira` | A drill raises the employee-safe `ServiceError`, chained to `SimulatedOutageError`, and never calls Jira. |
| `test_a_drill_takes_down_only_its_own_part` | `answer` fails only the answer model; `assistant` fails every model call. |
| `test_nothing_is_simulated_outside_the_drill_or_when_it_is_off` | The drill doesn't leak past its block; `None` is a no-op. |
| `test_the_api_applies_a_drill_to_that_turn_only` | `/chat` and `/chat/ticket/view` apply the field; the next turn without it works. |
| `test_a_drill_reaches_the_streamed_turn_which_runs_on_its_own_thread` | The streamed turn runs on a worker thread; the drill is set there too. |
| `test_an_unknown_drill_is_refused` | Only the four named drills are accepted (422). |
| `test_clear_cache_empties_the_shared_cache_and_says_how_many` | The endpoint reports how many answers it cleared, and 0 when no cache is wired. |
| `test_after_a_failed_status_check_the_email_is_kept_and_a_retry_works` | A turn that fails still keeps the email it gave, so the retry needs no repeat (found by a live drill). |
| `test_a_reply_without_the_email_asked_for_starts_a_fresh_turn` | A pending email request no longer traps every following message in a re-ask loop. |

## How to run

```bash
uv run pytest tests/test_outage_drill.py -v
```
