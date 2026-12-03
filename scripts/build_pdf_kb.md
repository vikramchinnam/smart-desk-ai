# `build_pdf_kb.py`

## Responsibility

One-off, re-runnable tooling that generates the sample **PDF** documents in the Knowledge
Base, so the binaries are reproducible and their text is reviewable in source control.

## What it produces

- `kb/hr/code-of-conduct.pdf`
- `kb/it/data-security-policy.pdf`
- `kb/onboarding/welcome-handbook.pdf`

## How to use

```bash
python scripts/build_pdf_kb.py      # requires the dev dependency fpdf2
```

## Notes

Tooling, not application code. PDFs are committed for **format diversity**; parsing them
into the index is a later slice (ticket T4), so these files give that work realistic
inputs. The generator uses `multi_cell(new_x=LMARGIN, new_y=NEXT)` so the text cursor
returns to the left margin between blocks (otherwise fpdf2 collapses the next block's
width).
