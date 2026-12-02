# `test_models.py`

**Seam under test:** construction/validation of the Pydantic models in
[`models.py`](../src/smartdesk/models.md).

## Why we need these tests

The spec enforces invariants **by type**, not by prompt. These tests prove the types
actually reject bad data — which is what lets the rest of the system trust its inputs.

| Test | Why it exists / what it catches |
|---|---|
| `test_ticket_draft_accepts_valid_mandatory_fields` | A valid `TicketDraft` constructs; optional `category`/`priority` default to `None`. |
| `test_ticket_draft_rejects_missing_mandatory_field` | Missing `description` fails — this *is* the "mandatory fields collected" guarantee for the later ticketing slice. |
| `test_ticket_draft_rejects_blank_summary` | Empty `summary` fails (not just missing) — a blank title is still invalid. |
| `test_ticket_draft_rejects_invalid_email` | A malformed email fails validation. |
| `test_employee_validates_email` | `Employee` accepts a valid email, rejects a non-email. |
| `test_retrieved_chunk_carries_citable_metadata` | A `RetrievedChunk` always carries the `doc_id`/`section` needed to cite it. |
| `test_citation_and_ticket_and_gold_question_construct` | The citation/ticket/eval models construct with expected fields. |
| `test_enums_expose_expected_values` | Enum values match the glossary exactly — catches a typo like `"Onboarding"`→`"onboarding"`. |

## How to run

```bash
uv run pytest tests/test_models.py -v
```
