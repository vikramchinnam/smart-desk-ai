# `parse.py`

## Responsibility

Read a Knowledge Base source document and produce a typed `ParsedDoc`. Two formats are
supported, both carrying the identity fields of `ChunkMetadata`
(`doc_id`, `title`, `domain`, `doc_type`):

- **Markdown** with a small `---` front-matter block (prose, procedures, tables).
- **JSON Q&A** — a `faq` document of `{question, answer}` pairs. Each pair is rendered as a
  `## question` section so the shared section chunker yields one citable chunk per pair.

`source` is derived from the file's path relative to the KB root so Citations point back at
a stable location.

## Public interface (the seam)

- `parse_markdown(text, source) -> ParsedDoc` — parse one Markdown document (pure).
- `parse_json(text, source) -> ParsedDoc` — parse one JSON Q&A document (pure).
- `parse_kb(kb_dir) -> list[ParsedDoc]` — walk a directory and parse every content file.
- `ParsedDoc` — `doc_id, title, domain, doc_type, source, body`.
- `ParseError` — raised when a document is malformed (missing/unclosed front-matter,
  invalid JSON, missing required key, empty `qa`, or a value that fails model validation).

## What `parse_kb` includes and skips

- **Parses:** `*.md` that begin with a `---` front-matter fence, and `*.json` Q&A files.
- **Skips, without error:** committed PDFs (parsing deferred to ticket T4), and Markdown
  with no front-matter — that's documentation (`SOURCES.md`, `GAPS.md`, `README`), not
  content.
- **Still raises** on Markdown that opens a front-matter fence but is malformed.

## Why it's shaped this way

The pure `parse_markdown`/`parse_json` functions are split from `parse_kb` so parsing rules
are testable without a filesystem. JSON Q&A is rendered to the same `## section` shape as
Markdown so one chunker serves both — no FAQ-specific chunking needed in this slice.
Front-matter is parsed by hand (no YAML dependency) because the format is tiny and
controlled.

## How to use

```python
from smartdesk.ingestion.parse import parse_kb
docs = parse_kb("kb")          # -> list[ParsedDoc], mixed md + json
```

## How it's verified

[`tests/test_parse.py`](../../../tests/test_parse.md) — front-matter and JSON extraction,
the `ParseError` paths, extension dispatch, PDF/doc skipping, and path→`source` derivation.
