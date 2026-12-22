# `eval/`

## Responsibility

Evaluation — the measuring instruments that make quality visible. T5 ships the dense
**retrieval control**: the gold set loader ([`gold.py`](gold.md)) and the Hit@k / MRR
retrieval evaluation ([`retrieval.py`](retrieval.md)).

## What's here

- [`gold.py`](gold.md) — load and validate `eval/gold_set.json` into `GoldQuestion`s.
- [`retrieval.py`](retrieval.md) — score a retriever: Hit@k and MRR, overall and per
  category, at `k` in `{1, 3, 5, 10}`.
- [`demo_prompts.py`](demo_prompts.md) — check the console's demo prompts still route and
  search the way their notes promise.

## Why it's shaped this way

The numbers this package records are the **control** every later retrieval change (BM25
hybrid in T11, cross-encoder re-ranker in T12) is measured against. The escalation
threshold eval (T6) and generation eval (T13) are later, separate instruments.

The committed baseline lives in [`eval/BASELINE.md`](../../../eval/BASELINE.md).
