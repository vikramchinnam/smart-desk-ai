# `test_eval_doc_counts.py`

**Seam under test:** the eval write-ups ([`eval/BASELINE.md`](../eval/BASELINE.md),
[`eval/THRESHOLD.md`](../eval/THRESHOLD.md), [`eval/GENERATION.md`](../eval/GENERATION.md))
and the [README](../README.md), checked against the committed `kb/` (via `parse_kb` +
`chunk_doc`) and [`eval/gold_set.json`](../eval/gold_set.json).

## Why we need these tests

The recorded metrics are evidence only for the knowledge base they were measured on. Adding
a document changes rankings, the top-1 score and possibly the fitted threshold T; adding gold
questions changes what is scored. If `kb/` or the gold set changes and nobody re-runs the
evals, the write-ups keep quoting stale numbers with nothing to flag it. These tests make
that drift fail CI.

| Test | What it guards |
|---|---|
| `test_quoted_counts_match_live_kb_and_gold_set[...]` | Each "today" count phrase (chunks, documents, questions, answerable, unanswerable) appears exactly once per file and equals the live count. One case per phrase, so a failure names the file and the figures. |

Only the "today" figures are checked; the historical first-record figures beside them
(59 chunks / 50 questions) are left alone. A phrase that is reworded so it no longer matches
also fails, so the guard can't pass vacuously.

## When it fails

Don't just edit the number. Re-run the evidence:

```bash
uv run smartdesk ingest          # rebuild ./.chroma from kb/
uv run smartdesk eval retrieval
uv run smartdesk eval threshold
uv run smartdesk eval generation
```

Then update the counts, results and "latest re-run" date in the three eval docs and the
README, with one line on what changed.

**Limit:** it checks counts, not content. A document edited in place with the same chunk
count won't trip it; re-run the evals by hand after substantive KB edits.

## How to run

```bash
uv run pytest tests/test_eval_doc_counts.py -v
```

Offline: no embeddings, no network.
