# `sparse.py`

## Responsibility

Sparse **BM25** retrieval — the lexical complement to dense (spec §6.2, T11). Ranks chunks
by weighted term overlap, so a rare query term that appears verbatim in a chunk pulls it up
regardless of semantic drift. Hand-rolled Okapi BM25, dependency-free, to match the
ingestion/retrieval stack's deterministic style (cf. `HashingEmbedder`).

## Public interface (the seam)

- `SparseRetriever(corpus)` — `corpus` is `list[(text, ChunkMetadata)]`, i.e.
  `ChromaIndex.all_chunks()`. Term statistics (df, idf, lengths) are precomputed once here.
- `retrieve(question, k=5) -> list[RetrievedChunk]` — ordered by descending BM25 score.

## Why it's shaped this way

BM25 needs the **whole corpus** in memory to compute term statistics, so unlike the dense
retriever (which queries Chroma per question) it is built from `index.all_chunks()`. A BM25
score is unbounded and only comparable *within* one query's ranking — it is **not** a
calibrated confidence — so it is used for ranking/diagnosis and fusion, never applied to the
escalation gate's absolute threshold. Okapi parameters are the standard `k1=1.5`, `b=0.75`;
a small stop-word list keeps ubiquitous function words from carrying weight.

## How to use

```bash
smartdesk eval retrieval --retriever sparse    # score BM25 alone on the gold set
```

```python
from smartdesk.retrieval.sparse import SparseRetriever
sparse = SparseRetriever(index.all_chunks())
```

## How it's verified

[`tests/test_retrieval_hybrid.py`](../../../tests/test_retrieval_hybrid.md) — lexical
match ranked first, a rare verbatim term made decisive, `k` cap, empty-corpus case.

Measured ladder and retention decision: [`eval/BASELINE.md`](../../../eval/BASELINE.md).
