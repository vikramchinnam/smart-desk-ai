# `trace.py`

## Responsibility

Records what the agent did on one turn — the route it chose and every backend call it made
— so the API and the Streamlit UI can show a live trace and an audit log.

## Public interface (the seam)

- `TraceEvent` — one step: `at`, `component` (`router`, `assistant_model`, `knowledge_base`,
  `ticketing`, `cache`), `action` (`route`, `classify`, `search`, `generate`, `create`, `list`,
  `comment`, `hit`, `store`, `skip`, `retry`), a short `detail`, and `ok` (false when the backend was
  unavailable). A cache `hit` records when the answer was stored, the search mode and whether
  it was an answer or a refusal; a `skip` records why the cache can't be used (`email`); a miss records nothing, since the search and store that follow show.
- `TraceRecorder(clock=datetime.now)` — collects a turn's events; `drain()` returns and
  resets them; `listen(listener)` hands each event to `listener` the moment it is recorded.
- `TraceRecorder.record_retry(attempt)` records one failed OpenAI attempt as an
  `assistant_model` `retry` step: `part=`, `attempt=1/3`, `error=` (`timeout`, `connection`,
  `http_503`, …), `took=`, `elapsed=` and `wait=` (`-` when no retry follows). It stays
  `ok`, because a retry is not an outage; if the call gives up, the call's own step is the
  failed one. `Conversation.send` hands it to `resilience.retry_listener` for the turn.
- A knowledge-base search's detail carries `mode=` (dense, bm25, hybrid or compare); hybrid
  and compare add what BM25 moved (`bm25_up`, `bm25_down`, `lift`, `drop`), and compare adds
  `dense_top=` and `hybrid_top=` (each ranking's doc ids, comma-separated).
- `traced_deps(deps, recorder) -> AgentDeps` — the same dependencies, each wrapped in a proxy
  that records the call's outcome and delegates unchanged. A knowledge-base search records
  the retriever's `mode`; in hybrid mode it also records what BM25 changed versus dense
  alone: `bm25_up` / `bm25_down` counts and the biggest move each way as
  `lift=doc:dense_rank>rank` / `drop=…`.

## Why it's shaped this way

Tracing sits at the dependency seam and the graph's conditional edge, so no node had to
change: a node can't forget to log, and the trace shows exactly the calls that reached a
backend. Details carry counts, ids and the session email a ticketing call ran as (the
authorization boundary of spec §9) — never message text or ticket content — so the audit log
is safe to show on screen. A `ServiceError` is recorded as a failed step and re-raised, so a
degraded turn still shows which backend was down.

## How it's verified

[`tests/test_trace.py`](../../../tests/test_trace.py) drives `Conversation.send` with offline
fakes and a fixed clock, checking event order, per-turn reset, the on-behalf email, that no
message text leaks, and outage marking.
