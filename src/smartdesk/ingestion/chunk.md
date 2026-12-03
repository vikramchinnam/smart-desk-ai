# `chunk.py`

## Responsibility

Split a `ParsedDoc` into citable `Chunk`s using a **type-aware chunk router** that
dispatches on `doc_type` (docs/spec.md §6.1) — the best way to cut a document depends on
its shape.

## Public interface (the seam)

- `chunk_doc(doc: ParsedDoc) -> list[Chunk]`
- `Chunk` — `text` + `ChunkMetadata` (identity fields + the `section`).

## Routing

| `doc_type` | Strategy |
|---|---|
| `procedure` | **Whole document as one chunk** — numbered steps are never split apart. |
| `faq` | **One chunk per `## question` section** — question and answer stay together. |
| `policy` | **Heading-aware:** one chunk per `## ` section; a section longer than the word budget is split into **overlapping windows** so a passage straddling a boundary is still retrievable. |
| `table` | **A whole-table chunk** (raw Markdown kept intact) **plus one serialized sentence per data row**, so a single-row lookup matches without parsing the whole table. |

## Why it's shaped this way

Each strategy protects retrievability for that shape: procedures stay whole so steps aren't
orphaned; policy overlap stops a boundary-straddling passage from being lost; table rows
become self-contained so "what's the SLA for a critical issue?" matches one row. Every
chunk carries full `ChunkMetadata`, so it stays citable regardless of strategy.

Section size is measured in **words** as a lightweight proxy for tokens (`_MAX_WORDS=350`,
`_OVERLAP_WORDS=60` ≈ the spec's "~300–500 tokens, ~60-token overlap"); a real tokenizer is
a later refinement.

## How to use

```python
from smartdesk.ingestion.chunk import chunk_doc
chunks = chunk_doc(parsed_doc)   # routed by parsed_doc.doc_type
```

## How it's verified

[`tests/test_chunk.py`](../../../tests/test_chunk.md) — one test per routing strategy
(whole / per-pair / heading-aware-with-overlap / row-serialized + whole-table) plus citable
metadata on every chunk.
