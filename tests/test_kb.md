# `test_kb.py`

**Seam under test:** the committed `kb/` directory itself, via
[`parse_kb`](../src/smartdesk/ingestion/parse.md) + `chunk_doc`.

## Why we need these tests

Ticket T3's acceptance criteria are about *content*, not code — they're easy to regress
silently (delete a doc, add an unparseable file, drop a format). These tests are the
executable form of those criteria, so the KB can't quietly fall below bar.

| Test | Acceptance criterion it guards |
|---|---|
| `test_whole_kb_ingests_cleanly` | AC-4 — every parsed doc produces chunks; nothing in `kb/` makes `parse_kb` raise. |
| `test_at_least_thirty_entries_across_all_four_domains` | AC-1 — ≥30 chunks spanning IT, HR, Onboarding, Payroll. |
| `test_every_doc_type_is_represented` | AC-2 — `policy`, `procedure`, `table`, `faq` all present. |
| `test_mixed_source_formats_are_present` | AC-2 — `.md`, `.json`, and `.pdf` files all exist. |
| `test_pdfs_are_parsed_and_chunked` | ≥2 PDFs present, all parsed (as `policy`) and chunked (the T4 behavior). |
| `test_deliberate_gaps_are_documented` | AC-3 — `GAPS.md` lists ≥5 omitted topics. |

> These read the real `kb/`, so they run offline (no embeddings/network) but are sensitive
> to KB content changes — update them deliberately if the KB's shape changes.

## How to run

```bash
uv run pytest tests/test_kb.py -v
```
