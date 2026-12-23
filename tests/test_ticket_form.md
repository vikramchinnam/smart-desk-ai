# `test_ticket_form.py`

**Seam under test:** the ticket drafter ([`drafter.py`](../src/smartdesk/agent/drafter.md)),
the escalate node's use of it, `Conversation.submit_ticket` (the ticket form's path) and the
`POST /chat/ticket` endpoint. Offline: a scripted classifier and drafter, and a fake
ticketing system that records every draft it is asked to create.

## Why we need these tests

The rubric lists the fields a ticket must carry and requires an explicit confirmation before
creation. These prove the draft carries all of them, that model output can't produce a
broken draft, and that the form can only create the ticket once, after a click, with the
session's email.

| Test | Why it exists / what it catches |
|---|---|
| `test_a_well_formed_draft_is_used_as_written` | Values are used, matched case-insensitively; a trailing full stop is dropped from the title. |
| `test_unusable_output_falls_back_to_the_plain_draft` | Bad JSON never breaks escalation. |
| `test_unknown_values_are_left_unset_and_long_summaries_are_cut` | Only real categories and priorities; the title stays one line. |
| `test_missing_summary_or_description_use_the_issue` | Mandatory fields are always filled. |
| `test_the_draft_carries_every_rubric_field_and_why_they_were_inferred` | Email, summary, description, category, priority and reasons reach the reply and the text draft; the drafter call is traced. |
| `test_a_drafter_outage_still_offers_the_plain_draft` | Outage fallback, recorded as handled rather than degraded. |
| `test_submitting_the_form_creates_the_ticket_with_the_edits` | Edits are used, the email stays the session's, the trace shows the form confirmation and the Jira create, and a second click is refused. |
| `test_cancelling_the_form_creates_nothing` | Cancel never calls the ticketing system. |
| `test_a_ticketing_outage_keeps_the_edited_draft_for_a_retry` | The employee's edits survive an outage. |
| `test_typing_yes_still_creates_the_drafted_ticket` | The chat/CLI path still works. |
| `test_no_draft_no_form` | Submitting with nothing pending is refused. |
| `test_the_ticket_endpoint_creates_from_the_form_and_refuses_without_a_draft` | HTTP contract: draft fields in `/chat`, 422 without fields, 200 create, 409 duplicate, 404 unknown session. |

## How to run

```bash
uv run pytest tests/test_ticket_form.py -v
```
