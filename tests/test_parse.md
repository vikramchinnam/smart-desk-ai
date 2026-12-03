# `test_parse.py`

**Seam under test:** `parse_markdown()` / `parse_json()` / `parse_kb()` in
[`parse.py`](../src/smartdesk/ingestion/parse.md).

## Why we need these tests

Parsing is the first stage of ingestion; if front-matter is read wrong, every downstream
Citation points at the wrong place. These tests pin both the happy path and each way a
document can be malformed.

| Test | Why it exists / what it catches |
|---|---|
| `test_parse_markdown_extracts_front_matter_and_body` | Front-matter fields map to the right `ParsedDoc` attributes and the `---` fence is stripped from the body. |
| `test_parse_markdown_rejects_missing_front_matter` | A document with no front-matter raises `ParseError` instead of silently indexing junk. |
| `test_parse_markdown_rejects_missing_required_key` | A missing required key (e.g. `doc_id`) is rejected. |
| `test_parse_json_builds_a_faq_doc_one_section_per_pair` | A JSON Q&A file becomes a `faq` doc; each pair chunks into one citable section (question → `section`, answer → body). |
| `test_parse_json_rejects_missing_key_and_bad_json` | Missing `qa` or invalid JSON raises `ParseError`. |
| `test_parse_kb_walks_directory_and_derives_source` | `parse_kb` finds `*.md` recursively, ignores non-content, and derives a POSIX `source` path relative to the KB root (stable Citations). |
| `test_parse_kb_dispatches_markdown_and_json_by_extension` | `.md` + `.json` are routed to their parsers by extension (PDF handling is covered in `test_pdf.py`). |
| `test_parse_kb_skips_markdown_without_front_matter` | Prose docs with no front-matter (`SOURCES.md`, `GAPS.md`) are treated as documentation and skipped. |

Uses pytest's `tmp_path` so the directory-walk tests touch a throwaway filesystem, never
the real `kb/`.

## How to run

```bash
uv run pytest tests/test_parse.py -v
```
