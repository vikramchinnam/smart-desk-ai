# `chunk.py`

## Responsibility

Split a `ParsedDoc` into citable `Chunk`s. For the walking skeleton this is a single,
section-aware splitter: the body is cut at each level-two (`## `) heading, and each
section becomes one chunk carrying that heading as its `section` — so a retrieved chunk
cites a precise place in a document. Text before the first heading is kept as a leading,
section-less chunk.

## Public interface (the seam)

- `chunk_doc(doc: ParsedDoc) -> list[Chunk]`
- `Chunk` — `text` + `ChunkMetadata` (the document's identity fields plus the `section`).

## Why it's shaped this way

Chunking by heading keeps each Citation pointed at a nameable section, and the metadata
travels onto every chunk so a Grounded Answer can attribute itself. The type-aware chunk
router in `docs/spec.md` §6.1 (different strategies per `doc_type`) is a later slice; this
is the minimal splitter the tracer bullet needs.

## How to use

```python
from smartdesk.ingestion.chunk import chunk_doc
chunks = chunk_doc(parsed_doc)
```

## How it's verified

[`tests/test_chunk.py`](../../../tests/test_chunk.md) — heading splitting, metadata carried
onto each chunk, headingless body as one section, and preamble-before-first-heading.
