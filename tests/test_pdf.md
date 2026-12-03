# `test_pdf.py`

**Seam under test:** `parse_pdf()` and PDF handling in `parse_kb()`
([`parse.py`](../src/smartdesk/ingestion/parse.md)).

## Why we need these tests

PDFs carry no front-matter, so their metadata is *derived* from where they live — a
convention that's easy to get subtly wrong. These tests pin that derivation and the
extraction. Test PDFs are generated on the fly with `fpdf2`, so the tests are
self-contained (no reliance on committed binaries).

| Test | Why it exists / what it catches |
|---|---|
| `test_parse_pdf_extracts_text_and_derives_metadata_from_path` | Text is extracted; `domain` comes from the folder, `doc_id` from folder+stem, `title` from the first line, `doc_type` defaults to `policy`. |
| `test_parse_pdf_rejects_a_pdf_outside_a_domain_folder` | A PDF not under `it/hr/onboarding/payroll` raises `ParseError` (no domain to derive). |
| `test_parse_kb_now_ingests_pdfs` | `parse_kb` discovers and parses PDFs (the T4 behavior change from "skipped"). |

## How to run

```bash
uv run pytest tests/test_pdf.py -v
```

Requires the `pymupdf` runtime dependency (extraction) and the `fpdf2` dev dependency
(generating the fixtures).
