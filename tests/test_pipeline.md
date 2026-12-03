# `test_pipeline.py`

**Seam under test:** `ingest_kb()` in
[`pipeline.py`](../src/smartdesk/ingestion/pipeline.md).

## Why we need these tests

`ingest_kb` is the glue that wires parse → chunk → embed → index. The stage functions are
tested individually elsewhere; this proves they compose — that a directory of documents
actually lands as the expected number of indexed chunks.

| Test | Why it exists / what it catches |
|---|---|
| `test_ingest_kb_indexes_every_chunk_and_reports_the_count` | A two-section `policy` yields two chunks (one per short `## ` section), the return value reports it, and `index.count()` agrees. Catches a stage that drops or double-counts chunks. |

Uses `tmp_path` + an ephemeral index, so it never touches the real `kb/` or `./.chroma`.

## How to run

```bash
uv run pytest tests/test_pipeline.py -v
```
