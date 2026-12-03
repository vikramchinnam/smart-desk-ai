# `retrieval/` — package

## Responsibility

Turn a question into the ranked Knowledge Base chunks that may answer it.

## Modules

| File | Role |
|---|---|
| [`dense.py`](dense.md) | `DenseRetriever` — the dense top-k baseline (the control) |
| [`sparse.py`](sparse.md) | `SparseRetriever` — in-house Okapi BM25 lexical retrieval |
| [`hybrid.py`](hybrid.md) | `HybridRetriever` — RRF fusion of dense + sparse (production) |
| [`rerank.py`](rerank.md) | `RerankRetriever` + `LexicalReranker` — cross-encoder re-rank (measured, not retained) |

## The ladder (spec §6.2)

The dense baseline is the control; BM25, hybrid fusion, and a cross-encoder re-ranker are
evidence-driven increments, each kept only if a measured Δ earns it. T11 landed sparse +
hybrid: the hybrid strictly dominates on the gold set and is now the production retriever;
sparse alone is a wash. T12 landed the re-ranker as a measurable rung but **dropped it**: the
hybrid was already perfect, and the re-ranker only regresses it on the gold set. Measured
ladder and the retention decisions: [`eval/BASELINE.md`](../../../eval/BASELINE.md).

## How it's verified

[`tests/test_retrieval.py`](../../../tests/test_retrieval.md),
[`tests/test_retrieval_hybrid.py`](../../../tests/test_retrieval_hybrid.md), and
[`tests/test_retrieval_rerank.py`](../../../tests/test_retrieval_rerank.py), over a real
(ephemeral) Chroma index.
