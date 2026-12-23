# `cache.py`

## Responsibility

Reuse a knowledge-base answer when the same question comes back, so a repeat skips both the
search and the answer model (and their cost and latency).

## Public interface (the seam)

- `AnswerCache(ttl_seconds=3600, max_entries=256, clock=time.monotonic, now=datetime.now)`:
  in-memory, thread-safe LRU with a time-to-live. `get(question, mode)`,
  `put(question, mode, result)`, `clear()`, `len()`.
- `AnswerStore`: the protocol the answer node depends on (`get`, `put`).
- `CachedAnswer`: a stored `AskResult` and when it was stored.
- `normalize(question)`: the form questions are matched in.
- Wired by `wiring.build_answer_cache(settings)` (`ANSWER_CACHE_TTL_SECONDS`,
  `ANSWER_CACHE_MAX_ENTRIES`); the API shares one cache across every session.

## Why it's shaped this way

- **The key is the normalised question plus the search mode.** The answer node reads only
  the current message (not the history), and the passages differ by mode, so nothing else
  can change the answer within one index.
- **Shared across sessions** because a knowledge-base answer doesn't depend on who asks. So
  a message containing an **email address is never cached** (the model can echo details
  from the question).
- **Compare shares Hybrid's entries but always searches.** Compare answers from the hybrid
  ranking, so its answer *is* the Hybrid answer: one entry serves both. Its point is the
  dense-versus-hybrid table, though, so `needs_search("compare")` makes the node run the
  search first and reuse only the answer, skipping the answer model (the slow, costly part).
  Asking in Hybrid then Compare, or Compare twice, makes one model call.
- **Refusals are cached too.** The node still turns a cached refusal into a ticket offer, so
  the employee sees exactly what a fresh refusal would give.
- **In memory, emptied on restart.** After `smartdesk ingest` the backend must restart anyway
  to reload the BM25 corpus, so a stored answer never outlives the index it came from.
  The time-to-live bounds how long a changed document could be answered from an old entry
  if the index were updated without a restart.
- **Traced, so it's never silent:** a hit is a step in the live trace ("Reused the answer
  saved at 16:05 · no search, no model call") and the reply carries a "⚡ From the answer
  cache" line in the chat (in Compare: "searched only for the comparison, no model call");
  a store is a step ("Saved"); and a question the cache must skip says why ("Not used:
  messages with an email address are never shared"). `skip_reason(question, mode)` gives
  that reason.

## How it's verified

[`tests/test_answer_cache.py`](../../../tests/test_answer_cache.md): the cache on a fake clock
(matching, modes, guards, expiry, LRU, concurrent writers) and the real graph with counting
fakes (a hit makes no search or model call, sessions share answers, a cached refusal still
offers a ticket, switching mode searches afresh).
