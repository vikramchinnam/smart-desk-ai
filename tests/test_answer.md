# `test_answer.py`

**Seam under test:** `answer_question()` in
[`answer.py`](../src/smartdesk/agent/answer.md).

## Why we need these tests

This is the "grounded or escalate" gate — the behavior ticket #20 cares about most. The
tests use a **fake retriever** (canned chunks + scores) and **spy/fake answerers**, so the
gate, the refusal, and in-code citation assembly are verified deterministically, with no
embeddings and no network.

| Test | Why it exists / what it catches |
|---|---|
| `test_grounded_question_is_answered_with_citations` | Above-threshold chunk → `answered=True`, prose returned, Citation from that chunk. |
| `test_question_with_no_retrieved_chunks_is_refused` | Zero chunks → refusal with the exact phrase, no citations, **answerer never called** (an `ExplodingAnswerer` fails the test if it is). |
| `test_question_below_threshold_is_refused_not_fabricated` | Chunks below `min_score` → refuse, don't fabricate (the score gate). |
| `test_only_chunks_above_threshold_are_grounded_on_and_cited` | The answerer is handed, and cites, only the above-threshold chunk. |
| `test_llm_self_assessment_of_insufficient_context_becomes_a_refusal` | A chunk clears the score gate but the model declines → still a clean refusal, no citations (the **second gate**). |
| `test_citations_cover_only_the_passages_the_answer_used` | The answer citing `[2]` → only that chunk is cited, not all survivors. |
| `test_citations_fall_back_to_all_grounded_when_answer_cites_nothing` | No `[n]` markers → cite all grounded chunks (safe fallback). |
| `test_citations_are_deduplicated_by_document_and_section` | Repeated `(doc_id, section)` → one Citation. |
| `test_refusal_offers_a_ticket_so_the_flow_can_escalate` | The refusal offers a Support Ticket (sets up Escalation). |
| `test_rejects_non_positive_k[0/-1]` | `k <= 0` raises `ValueError`. |

## How to run

```bash
uv run pytest tests/test_answer.py -v
# just the two-gate case:
uv run pytest tests/test_answer.py -k self_assessment
```
