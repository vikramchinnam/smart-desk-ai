# `index.py`

## Responsibility

A thin wrapper over a single ChromaDB collection configured for cosine distance. It hides
Chroma's flat-metadata constraints (no `None` values; enums stored as their string values)
so callers work in terms of `Chunk` / `ChunkMetadata`.

## Public interface (the seam)

- `ChromaIndex.persistent(path, name="knowledge_base")` — the production target; survives
  across processes.
- `ChromaIndex.ephemeral(name=None)` — in-memory, used by tests. Gets a unique collection
  name by default because Chroma's in-memory client is a per-process singleton; without
  that, collections leak between tests.
- `add(chunks, embeddings)` — upsert with stable ids `"<doc_id>::<ordinal-within-doc>"`.
- `query(embedding, k) -> list[(text, ChunkMetadata, cosine_similarity)]`.
- `count() -> int`.
- `all_chunks() -> list[(text, ChunkMetadata)]` — the whole corpus, read in one call so a
  sparse/BM25 index (`retrieval/sparse.py`) can compute term statistics in memory. Order is
  Chroma's and not meaningful.

## Why it's shaped this way

Stable ids + `upsert` make re-ingestion **idempotent**: re-running `smartdesk ingest`
replaces a document's chunks rather than duplicating them. Cosine distance is converted to
a similarity (`1 - distance`) so a higher score means more relevant, which is what the
grounding gate thresholds on.

## How to use

```python
from smartdesk.ingestion.index import ChromaIndex
index = ChromaIndex.persistent("./.chroma")
index.add(chunks, embeddings)
hits = index.query(query_vec, k=5)
```

## How it's verified

[`tests/test_retrieval.py`](../../../tests/test_retrieval.md) exercises it through the
`DenseRetriever` seam, including a persistence reopen and an idempotent re-ingest.
