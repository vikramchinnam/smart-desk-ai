# `test_chunk.py`

**Seam under test:** `chunk_doc()` in [`chunk.py`](../src/smartdesk/ingestion/chunk.md).

## Why we need these tests

Chunk boundaries decide what a Citation can point at and what the retriever can match.
These tests pin the section-aware splitting rules and prove metadata survives onto every
chunk.

| Test | Why it exists / what it catches |
|---|---|
| `test_chunk_doc_splits_on_level_two_headings` | Each `## ` heading starts a new chunk; the heading text becomes the chunk's `section`. |
| `test_chunk_doc_carries_document_metadata_onto_each_chunk` | `doc_id`, `title`, `domain`, `source` ride onto every chunk — without this an answer can't attribute itself. |
| `test_chunk_doc_treats_headingless_body_as_one_section` | A flat document becomes a single `section=None` chunk, not zero chunks. |
| `test_chunk_doc_keeps_preamble_before_first_heading` | Text before the first heading isn't dropped — it's a leading section-less chunk. |

## How to run

```bash
uv run pytest tests/test_chunk.py -v
```
