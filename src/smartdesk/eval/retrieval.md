# `retrieval.py`

## Responsibility

Retrieval evaluation — score a retriever against the doc-level gold set with **Hit@k** and
**MRR**, overall and per category, at `k` in `{1, 3, 5, 10}`. This is the control every
later retrieval change (hybrid T11, re-ranker T12) is measured against.

## Public interface (the seam)

- `evaluate_retrieval(questions, retriever, k_values=K_VALUES, pool=50) -> RetrievalReport`
- `format_report(report, title="Dense retrieval baseline") -> str` — aligned terminal
  table; `title` names the tier being scored.
- `ranked_doc_ids(retriever, question, pool) -> list[str]` — the chunk→doc collapsing step.
- `RetrievalReport` / `Metrics` — the result shapes; `Retriever` — the scored seam
  (satisfied by `DenseRetriever`, `SparseRetriever`, and `HybridRetriever`).

## Why it's shaped this way

Labels are document-level but the retriever returns **chunks**, so each question's chunk
pool is collapsed to unique `doc_id`s at their best (first) rank before scoring:

- **Hit@k** — 1 if a relevant doc is within the first `k` docs, else 0.
- **MRR@k** — `1 / rank` of the first relevant doc if within `k`, else 0.

Only the answerable gold questions are scored (via `gold.answerable`); the unanswerable
negatives belong to the threshold eval (T6). A single query retrieves a `pool` of chunks
(default 50, comfortably more than `max(k)` because chunks share doc ids) and all `k`
values are read off that one ranking — one retrieval per question.

## How to use

```bash
smartdesk eval retrieval                       # dense control, against ./.chroma
smartdesk eval retrieval --retriever hybrid    # score a ladder tier (dense/sparse/hybrid)
smartdesk eval retrieval --gold path/to/gold_set.json
```

The measured ladder (dense → +BM25 → +hybrid) and the retention decision live in
[`eval/BASELINE.md`](../../../eval/BASELINE.md).

## How it's verified

[`tests/test_eval_retrieval.py`](../../../tests/test_eval_retrieval.md) — chunk→doc
collapsing, first-relevant-rank, Hit@k/MRR arithmetic and k-monotonicity, per-category
grouping with negatives excluded, and report rendering. Offline with the
`HashingEmbedder` over a real ephemeral Chroma index.

Committed baseline numbers: [`eval/BASELINE.md`](../../../eval/BASELINE.md).
