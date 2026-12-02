# `retrieval/` — package

## Responsibility

Turn a question into the ranked Knowledge Base chunks that may answer it.

## Modules

| File | Role |
|---|---|
| [`dense.py`](dense.md) | `DenseRetriever` — the dense top-k baseline |

## Walking-skeleton scope

Only the dense baseline ships here (spec §6.2). BM25, hybrid fusion, and a cross-encoder
re-ranker are later, evidence-driven increments — each kept only if a measured Δ earns it.

## How it's verified

[`tests/test_retrieval.py`](../../../tests/test_retrieval.md), over a real (ephemeral)
Chroma index.
