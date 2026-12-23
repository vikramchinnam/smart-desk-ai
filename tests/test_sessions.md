# `test_sessions.py`

**Seam under test:** [`sessions.py`](../src/smartdesk/api/sessions.md): the bounded session
registry, and its HTTP surface in [`api/main.py`](../src/smartdesk/api/main.py).

## Why we need these tests

The backend keeps every conversation in memory. These tests pin that it stays bounded: idle
sessions expire, the cap holds (even under concurrent requests), and a client is told *why*
its session is gone. A fake clock makes expiry exact and instant.

| Test | Why it exists / what it catches |
|---|---|
| `test_a_session_used_within_the_ttl_stays_live` | no early expiry. |
| `test_an_idle_session_expires_at_the_ttl` | expiry at exactly the TTL, counted, removed. |
| `test_using_a_session_resets_its_idle_clock` | the TTL is *idle* time, not age. |
| `test_ttl_zero_never_expires` | 0 turns expiry off. |
| `test_expired_sessions_are_swept_when_another_session_is_used` | sweeping doesn't depend on the expired session being asked for. |
| `test_the_cap_evicts_the_least_recently_used_session` | LRU, not oldest-created. |
| `test_an_unknown_id_has_no_end_reason` | a never-issued id isn't reported as expired. |
| `test_lowering_the_cap_ends_the_oldest_sessions_at_once` / `test_shortening_the_ttl_expires_idle_sessions_at_once` | new limits apply immediately. |
| `test_limits_reject_nonsense` | negative TTL or a cap of 0 is refused. |
| `test_concurrent_new_sessions_never_exceed_the_cap` | the lock holds under parallel creation. |
| `test_session_settings_*` / `test_an_invalid_session_setting_is_named` | the env vars load with no secrets, default sensibly, and fail fast by name. |
| `test_sessions_endpoint_reports_limits_and_counts` | `GET /sessions`. |
| `test_an_expired_session_gets_a_404_that_says_so` / `test_an_evicted_session_gets_a_404_that_says_so` / `test_a_never_issued_session_is_unknown` | the 404 detail and `X-Session-Ended` header the console relies on. |
| `test_limits_can_be_changed_while_running` / `test_invalid_limits_are_rejected` | `POST /sessions/limits`. |
