# `ingestion/` — package

## Responsibility

Turns Knowledge Base source documents into indexed, citable chunks. This is the
`source → parse → chunk → embed → index` pipeline from `docs/spec.md` §6.1.

## Modules

| File | Role |
|---|---|
| [`parse.py`](parse.md) | source document → typed `ParsedDoc` (front-matter + body) |
| [`chunk.py`](chunk.md) | `ParsedDoc` → section-aware `Chunk`s |
| [`embed.py`](embed.md) | `Embedder` seam: OpenAI (prod) / Hashing (offline) |
| [`index.py`](index.md) | `ChromaIndex` — persistent, cosine-distance vector store |
| [`pipeline.py`](pipeline.md) | `ingest_kb()` — wires the four stages together |

## How it's used

Drive it from the CLI with `smartdesk ingest` (see [`../cli.md`](../cli.md)), or call
`ingest_kb(kb_dir, embedder, index)` directly.

## How it's verified

Each stage has its own test (`tests/test_parse.py`, `test_chunk.py`, `test_embed.py`,
`test_retrieval.py`, `test_pipeline.py`); the whole pipeline is exercised end-to-end in
`tests/test_ask_flow.py`.
