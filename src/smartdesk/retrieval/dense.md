# `dense.py`

## Responsibility

Dense top-k retrieval — the baseline retriever (spec §6.2). Embeds the question with the
**same** `Embedder` used at ingestion time, queries the `ChromaIndex`, and returns ranked
`RetrievedChunk`s.

## Public interface (the seam)

- `DenseRetriever(embedder, index)`
- `retrieve(question, k=5) -> list[RetrievedChunk]` — ordered by descending cosine
  similarity; each chunk carries its `score` (cosine similarity in `[0, 1]`) and `rank`.

## Why it's shaped this way

Scores are cosine similarities so a higher number means more relevant, and the grounding
gate can threshold on them directly. Reusing the ingestion-time `Embedder` guarantees query
and document vectors live in the same space.

## How to use

```python
from smartdesk.retrieval.dense import DenseRetriever
retriever = DenseRetriever(embedder=embedder, index=index)
hits = retriever.retrieve("how do I reset my password?", k=5)
```

## How it's verified

[`tests/test_retrieval.py`](../../../tests/test_retrieval.md) — relevant chunk ranked
first, on-topic vs off-topic score separation, persistence reopen, idempotent re-ingest.
