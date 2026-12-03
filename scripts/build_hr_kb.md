# `build_hr_kb.py`

## Responsibility

One-off, re-runnable tooling that builds the HR portion of the Knowledge Base from a public
Hugging Face dataset (`strova-ai/hr-policies-qa-dataset`) and reshapes it to NovaTech.

## What it does

1. Fetches rows via the HF **datasets-server HTTP API** (stdlib `urllib` — no dependency).
2. Extracts the user/assistant turns as `{question, answer}` pairs.
3. Rewrites the dataset's embedded employer ("Kreeda Labs") and generic "the company"
   wording to **NovaTech**.
4. Buckets pairs into topics by keyword and writes `kb/hr/hr-*-faq.json`.

## How to use

```bash
python scripts/build_hr_kb.py
```

Output and provenance: `kb/hr/hr-leave-and-benefits-faq.json`,
`kb/hr/hr-conduct-and-workplace-faq.json`, documented in
[`kb/hr/SOURCES.md`](../kb/hr/SOURCES.md).

## Notes

Tooling, not application code — not imported by `smartdesk` and not type-checked by
`mypy src`. The generated JSON is committed, so you don't need to run this to use the KB;
re-run it only to refresh or re-curate the HR content. Selection is deterministic (topic
keyword + order + per-topic cap).
