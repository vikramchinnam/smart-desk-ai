# `test_parse.py`

**Seam under test:** `parse_markdown()` / `parse_kb()` in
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
| `test_parse_kb_walks_directory_and_derives_source` | `parse_kb` finds `*.md` recursively, ignores non-markdown, and derives a POSIX `source` path relative to the KB root (stable Citations). |

Uses pytest's `tmp_path` so the directory-walk test touches a throwaway filesystem, never
the real `kb/`.

## How to run

```bash
uv run pytest tests/test_parse.py -v
```
