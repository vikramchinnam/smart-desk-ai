# `test_gold_set.py`

**Seam under test:** the committed [`eval/gold_set.json`](../eval/gold_set.json) and the
loader in [`gold.py`](../src/smartdesk/eval/gold.md), cross-checked against the real
knowledge base via [`parse.py`](../src/smartdesk/ingestion/parse.md).

## Why we need these tests

The gold set is data, not code, so nothing else would catch it drifting out of spec or
referencing a document that no longer exists. These guard T5's acceptance criteria and the
one invariant that makes the metric meaningful: every label points at a real `doc_id`.

| Test | Why it exists / what it catches |
|---|---|
| `test_gold_set_has_at_least_forty_questions` | AC: ≥40 questions. |
| `test_gold_set_has_ten_to_fifteen_unanswerable_negatives` | AC: 10–15 negatives, each with no relevant docs. |
| `test_question_ids_are_unique` | Duplicate ids would silently double-count. |
| `test_every_answerable_question_has_doc_level_labels` | AC: doc-level labels present on every answerable question. |
| `test_both_domains_are_covered` | Both IT and HR appear. |
| `test_every_relevant_doc_id_exists_in_the_knowledge_base` | A label pointing at a missing doc is an un-scorable, always-miss question — caught by parsing `kb/` and diffing. |
| `test_load_gold_set_raises_on_missing_file` / `test_load_gold_set_raises_on_malformed_entry` | The loader fails loudly, not silently. |

## How to run

```bash
uv run pytest tests/test_gold_set.py -v
```
