# `parse.py`

## Responsibility

Read a Knowledge Base source document (Markdown with a small `---` front-matter block)
and produce a typed `ParsedDoc`. The front-matter carries the identity fields of
`ChunkMetadata` (`doc_id`, `title`, `domain`, `doc_type`); `source` is derived from the
file's path relative to the KB root so Citations point back at a stable location.

## Public interface (the seam)

- `parse_markdown(text, source) -> ParsedDoc` — parse one document (pure; no filesystem).
- `parse_kb(kb_dir) -> list[ParsedDoc]` — walk a directory and parse every `*.md`.
- `ParsedDoc` — `doc_id, title, domain, doc_type, source, body`.
- `ParseError` — raised when front-matter is missing, unclosed, missing a required key,
  or fails model validation (e.g. an unknown `domain`).

## Why it's shaped this way

`parse_markdown` is split out from `parse_kb` so the parsing rules can be tested as a pure
function, without touching the filesystem. Front-matter is parsed by hand (no YAML
dependency) because the format is deliberately tiny and controlled.

## How to use

```python
from smartdesk.ingestion.parse import parse_kb
docs = parse_kb("kb")          # -> list[ParsedDoc]
```

## How it's verified

[`tests/test_parse.py`](../../../tests/test_parse.md) — front-matter extraction, the three
`ParseError` paths, and path→`source` derivation.
