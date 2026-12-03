# `test_chunk.py`

**Seam under test:** the type-aware `chunk_doc()` router in
[`chunk.py`](../src/smartdesk/ingestion/chunk.md).

## Why we need these tests

The router cuts each `doc_type` differently, and each strategy exists to protect
retrievability for that shape. These tests pin one strategy each, so a change to one
routing path can't silently break another.

| Test | Why it exists / what it catches |
|---|---|
| `test_procedure_is_one_whole_chunk` | `procedure` → a single chunk; numbered steps are never split across chunks. |
| `test_faq_is_one_chunk_per_pair` | `faq` → one chunk per `## question`, cited by the question. |
| `test_policy_small_sections_are_one_chunk_each` | `policy` → one chunk per short `## ` section, heading carried as `section`. |
| `test_policy_large_section_is_split_with_overlap` | A long policy section splits into ≥2 windows that **overlap** and lose no content — a boundary-straddling passage stays retrievable. |
| `test_table_yields_row_chunks_and_a_whole_table_chunk` | `table` → one serialized sentence per data row **plus** a whole-table chunk keeping the raw Markdown. |
| `test_every_chunk_carries_citable_metadata` | Every chunk, whatever the strategy, carries `doc_id`/`domain`/`doc_type`/`source`. |

## How to run

```bash
uv run pytest tests/test_chunk.py -v
# just the overlap case:
uv run pytest tests/test_chunk.py -k overlap
```
