# `test_ask_flow.py`

**Seam under test:** the whole walking skeleton together — `ingest_kb` → `ChromaIndex`
(persistent) → `DenseRetriever` → `answer_question` — over the **real** seed `kb/`.

## Why we need these tests

This is the executable form of ticket #20's acceptance criteria. Every other test file
isolates one stage; this one proves the stages work **together** on the real Knowledge
Base. It uses the deterministic `HashingEmbedder` and a no-LLM `StitchingAnswerer`, so it
runs offline and in CI, yet goes through a real persistent Chroma index.

| Test | Acceptance criterion it proves |
|---|---|
| `test_password_reset_question_is_answered_with_citations` | AC-2 — a password-reset question returns an answer with a Citation to `it-password-reset`. |
| `test_out_of_scope_question_is_refused_not_fabricated` | AC-3 — a deliberate-gap question (parking) yields the explicit refusal with no citations, not a fabricated answer. |

AC-1 (ingest builds a **persistent** index) is covered by the persistence test in
[`test_retrieval.py`](test_retrieval.md); here the fixture ingests into a persistent index
under `tmp_path` and asserts chunks were produced.

> The real OpenAI + ChromaDB path (what an evaluator runs) is verified manually via
> `smartdesk ingest` / `smartdesk ask` — see the PR evidence and
> [`../README.md`](../README.md).

## How to run

```bash
uv run pytest tests/test_ask_flow.py -v
```
