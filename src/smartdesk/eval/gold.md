# `gold.py`

## Responsibility

Load and validate the evaluation gold set — the labelled questions the retrieval (and
later generation) evaluations score against.

## Public interface (the seam)

- `load_gold_set(path) -> list[GoldQuestion]` — parse + validate; raises `GoldSetError`
  on a missing file, bad JSON, or an entry that fails model validation.
- `answerable(questions) -> list[GoldQuestion]` — the subset with document-level labels
  (answerable **and** carrying `relevant_doc_ids`); this is the retrieval eval's scope.
- `GoldSetError` — the single error type callers catch.

## Why it's shaped this way

Labels are at the **document** level: `relevant_doc_ids` names source documents by the
same `doc_id` carried on every indexed chunk, so a hit is scored by document, not by
chunk. The `~10-15` unanswerable questions (the `kb/GAPS.md` topics) carry no relevant
docs and are filtered out here; they are the negatives for the threshold eval (T6).

## How to use

```python
from smartdesk.eval.gold import answerable, load_gold_set
scored = answerable(load_gold_set("eval/gold_set.json"))
```

## How it's verified

[`tests/test_gold_set.py`](../../../tests/test_gold_set.md) — the committed gold set meets
T5's acceptance criteria (≥40 questions, 10–15 negatives, unique ids, doc-level labels)
and every labelled `doc_id` exists in the real knowledge base; loader errors on missing /
malformed input.
