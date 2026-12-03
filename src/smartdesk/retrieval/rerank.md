# `rerank.py`

## Responsibility

Cross-encoder re-ranking — the retrieve-then-rerank cascade (spec §6.2, T12 increment 2).
A first-stage retriever (the hybrid) narrows the corpus to a candidate pool; the re-ranker
re-scores each `(question, chunk)` pair *jointly* and re-orders. **Measured but NOT
retained**: on the gold set the hybrid is already perfect, and the re-ranker only regresses
it (overall Hit@1 1.000 → 0.973, and Hit@3 1.000 → 0.973, below even the dense control). The
production retriever stays the hybrid — see `eval/BASELINE.md`.

## Public interface (the seam)

- `Reranker` (Protocol) — `score(question, texts) -> list[float]`; the seam a neural
  cross-encoder (e.g. `bge-reranker-base`) would also satisfy. Scores are comparable only
  *within* one call's list.
- `LexicalReranker()` — a deterministic, dependency-free cross-encoder stand-in. Scores a
  pair by the fraction of the query's distinct content tokens the chunk covers; an empty
  (all-stop-word) query scores every candidate 0.0.
- `RerankRetriever(base, reranker, *, candidate_pool=50)` —
  `retrieve(question, k=5) -> list[RetrievedChunk]`: re-orders `base`'s candidate pool by the
  re-ranker score, ties broken by the first-stage rank. Each chunk keeps the **dense cosine**
  it arrived with (not the re-ranker score); only `rank` is reassigned.

## Why it's shaped this way

A cross-encoder's value over dense/sparse is scoring the query and chunk *together* instead
of in isolation, so it is applied as a re-ranker over a small pool the cheap first stage has
already found — the standard cascade. `LexicalReranker` is in-house and offline for the same
reason as the hand-rolled BM25 (`sparse.py`) and the `HashingEmbedder`: the corpus is tiny,
and keeping it in-process makes the ladder reproducible and unit-testable with no model
download. A neural cross-encoder would slot in behind the `Reranker` Protocol unchanged.

Like `hybrid.py`, the carried **score stays the dense cosine**. The re-ranker score is
uncalibrated and not comparable across queries, so folding it into the escalation gate's
absolute-confidence threshold `T` (eval/THRESHOLD.md) would break the answerable/unanswerable
separation. Re-ranking changes *order*, never *confidence* — so `T` re-fits to the same 0.40.

## How to use

```bash
smartdesk eval retrieval --retriever rerank     # score the T12 rung of the ladder
smartdesk eval threshold --retriever rerank     # re-fit T on the rerank tier (→ 0.40)
```

```python
from smartdesk.retrieval.rerank import LexicalReranker, RerankRetriever
retriever = RerankRetriever(hybrid, LexicalReranker())
```

## How it's verified

[`tests/test_retrieval_rerank.py`](../../../tests/test_retrieval_rerank.py) — the re-ranker
scores full query coverage highest and an empty query zero; the cascade surfaces the relevant
chunk, preserves the first-stage dense cosine (not the re-ranker score) in `[0, 1]`, falls
back to the first-stage order when the re-ranker is indifferent, returns at most `k`, and
satisfies the retriever protocol.
