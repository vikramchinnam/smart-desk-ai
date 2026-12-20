# `switch.py`

## Responsibility

Lets a client pick the knowledge-base **search mode per turn**, so the console can show what
each retriever contributes: `dense`, `bm25`, `hybrid` (the default) or `compare`.

## Public interface (the seam)

- `SearchMode` — `Literal["dense", "bm25", "hybrid", "compare"]`; `SEARCH_MODES` lists them.
- `SwitchableRetriever(dense, sparse, hybrid, *, mode="hybrid")` — satisfies the agent's
  `Retriever` protocol.
  - `use(mode)` — search in `mode` from the next call; `ValueError` for an unknown mode.
  - `mode` — the current mode (the trace reads it as `mode=`).
  - `retrieve(question, k=5)` — the top `k` chunks in the current mode.
  - `compared` — in `compare` mode, dense alone's top `k` from the last search; else `None`.

## Why it's shaped this way

- **BM25-only is ranked by BM25 but scored by dense cosine.** The grounding gate reads a
  chunk's score as a 0–1 confidence (`DEFAULT_MIN_SCORE` 0.40), and a BM25 score is
  unbounded. Scoring BM25's results by their dense cosine keeps "I don't know" meaning the
  same thing in every mode; a chunk dense would not rank at all scores 0.0.
- **Compare answers from the hybrid.** The reply is the production behaviour; the extra
  dense search only feeds the trace, so the Employee can see the two rankings side by side.
- **One instance per conversation.** `build_conversation` runs once per session, and a
  conversation runs one turn at a time, so switching the mode never affects another session.
  `RETRIEVER` only sets the mode a new session starts in.
