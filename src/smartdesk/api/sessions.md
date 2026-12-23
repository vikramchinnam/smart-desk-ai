# `sessions.py`

## Responsibility

Hold each browser client's live `Conversation` by session id, and keep that map bounded:
an idle session expires, and there's a cap on how many live at once. Without this, a long
demo or a curious visitor grows the backend's memory without limit.

## Public interface (the seam)

- `SessionLimits(ttl_seconds=3600, max_sessions=500)`: idle seconds before a session
  expires (0: never), and the most sessions alive at once.
- `SessionRegistry(factory, limits=None, *, clock=time.monotonic)`: thread-safe.
  `new()`, `get(id)` (marks the session used), `resolve(id | None)`, `configure(limits)`
  (applies at once), `stats()`, `len()`.
- `SessionEnded(session_id, reason)`: raised for an id that isn't live; `reason` is
  `"expired"`, `"evicted"`, or `None` if it was never issued (or the backend restarted).
- `SessionStats`: limits plus `active`, and `expired` / `evicted` totals since start.

## Why it's shaped this way

- **Swept when used, no background thread.** Entries are kept oldest-used first, so each
  call drops expired sessions from the front, and the cap evicts from the same end (least
  recently used). That costs nothing for the sessions it doesn't remove.
- **Ended ids remember why** (the last 1024), so the API's 404 can say *expired* or *closed
  for room* in its `X-Session-Ended` header, and the console tells the employee which one
  happened rather than a vague "your session ended".
- **The limits can change while running** (`POST /sessions/limits`), so the console's
  Resilience drills can show expiry and eviction in seconds instead of an hour. A restart
  goes back to `SESSION_TTL_SECONDS` / `SESSION_MAX_COUNT`.
- **A turn in flight is never cut off.** Ending a session only removes it from the map; a
  request already holding the conversation finishes normally.
- **Generic over the stored value**, so the tests use plain objects with a fake clock.

## How to use

```python
registry = SessionRegistry(factory, SessionLimits(ttl_seconds=1800, max_sessions=200))
session_id, conversation = registry.resolve(None)      # a new session
try:
    _, conversation = registry.resolve(session_id)
except SessionEnded as exc:
    ...  # exc.reason: "expired", "evicted" or None
```

## How it's verified

[`tests/test_sessions.py`](../../../tests/test_sessions.md): expiry, idle-clock reset, TTL 0,
LRU eviction, live reconfiguration, concurrent creation under the cap, the settings, and the
HTTP surface (`/sessions`, `/sessions/limits`, the 404 reasons).
