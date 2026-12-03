# `parse.py`

## Responsibility

Read a Knowledge Base source document and produce a typed `ParsedDoc`. Two formats are
supported, both carrying the identity fields of `ChunkMetadata`
(`doc_id`, `title`, `domain`, `doc_type`):

- **Markdown** with a small `---` front-matter block (prose, procedures, tables).
- **JSON Q&A** — a `faq` document of `{question, answer}` pairs. Each pair is rendered as a
  `## question` section so the shared section chunker yields one citable chunk per pair.
- **PDF** — prose policy. PDFs carry no front-matter, so metadata is derived from the
  file's path: `domain` from the top-level folder under `kb/` (`it`→IT, `hr`→HR, …),
  `doc_id` from folder + filename stem, `title` from the first line of extracted text, and
  `doc_type` defaults to `policy`. Text is extracted with `pymupdf`.

`source` is derived from the file's path relative to the KB root so Citations point back at
a stable location.

## Public interface (the seam)

- `parse_markdown(text, source) -> ParsedDoc` — parse one Markdown document (pure).
- `parse_json(text, source) -> ParsedDoc` — parse one JSON Q&A document (pure).
- `parse_pdf(path, source) -> ParsedDoc` — extract a PDF's text and derive its metadata.
- `parse_kb(kb_dir) -> list[ParsedDoc]` — walk a directory and parse every content file.
- `ParsedDoc` — `doc_id, title, domain, doc_type, source, body`.
- `ParseError` — raised when a document is malformed (missing/unclosed front-matter,
  invalid JSON, missing required key, empty `qa`, a PDF outside a domain folder, or a value
  that fails model validation).

## What `parse_kb` includes and skips

- **Parses:** `*.md` that begin with a `---` front-matter fence, `*.json` Q&A files, and
  `*.pdf` files (under a domain folder).
- **Skips, without error:** Markdown with no front-matter — that's documentation
  (`SOURCES.md`, `GAPS.md`, `README`), not content.
- **Still raises** on Markdown that opens a front-matter fence but is malformed, or a PDF
  outside a recognised domain folder.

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

- [`tests/test_parse.py`](../../../tests/test_parse.md) — front-matter and JSON extraction,
  the `ParseError` paths, extension dispatch, doc skipping, and path→`source` derivation.
- [`tests/test_pdf.py`](../../../tests/test_pdf.md) — PDF text extraction, path-derived
  metadata, the unknown-folder error, and `parse_kb` ingesting PDFs.
