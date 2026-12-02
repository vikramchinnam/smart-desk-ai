# `pipeline.py`

## Responsibility

The single entry point that wires the ingestion stages together:
`source → parse → chunk → embed → index`.

## Public interface (the seam)

- `ingest_kb(kb_dir, embedder, index) -> int` — parse, chunk, embed, and index every
  document under `kb_dir`; returns the number of chunks indexed.

## Why it's shaped this way

Taking `embedder` and `index` as arguments (rather than constructing them) is what lets the
CLI inject the OpenAI + persistent-Chroma production path while tests inject the
`HashingEmbedder` + ephemeral index — the same code path, verified offline. Because the
underlying `index.add` upserts by stable id, `ingest_kb` is re-runnable.

## How to use

```python
from smartdesk.ingestion.pipeline import ingest_kb
n = ingest_kb("kb", embedder=embedder, index=index)
```

## How it's verified

[`tests/test_pipeline.py`](../../../tests/test_pipeline.md) — chunk count reported and
indexed. The real knowledge base is ingested end-to-end in
[`tests/test_ask_flow.py`](../../../tests/test_ask_flow.md).
