# `test_ticketing.py`

**Seams under test:** the ticketing package
([`port.py`](../src/smartdesk/ticketing/port.md) and its adapters,
[`email_map.py`](../src/smartdesk/ticketing/email_map.md)), the HITL escalation flow
([`agent/escalate.py`](../src/smartdesk/agent/escalate.md)), and the ticket-status read path
([`agent/status.py`](../src/smartdesk/agent/status.md)).

## Why we need these tests

The **T7 write path** — the rubric-B guarantees: mandatory fields collected, creation only
after explicit confirmation, id/link returned, `email → ticket` persisted. The **T8 read
path** — the rubric-C guarantees: status fetched via the adapter filtered strictly by the
asserted email, multiple tickets listed for selection, a graceful none-found message that
does not disclose whether an email exists, and a prompt-injection attempt to enumerate
other users' tickets that fails. Everything runs offline: the Jira adapter is driven through
an **injected transport** (no network), and the email map uses `:memory:` / `tmp_path`.

| Test | Why it exists / what it catches |
|---|---|
| `test_ticket_draft_requires_every_mandatory_field` | email/summary/description are mandatory — construction fails if any is missing (rubric B). |
| `test_ticket_draft_rejects_empty_mandatory_text` | blank summary/description is not "present". |
| `test_ticket_draft_rejects_invalid_email` | the reporter email is validated. |
| `test_fake_adapter_mints_sequential_ids_and_returns_a_link` | fake behaves like a real project: `SD-1`, `SD-2`, Open, with a link. |
| `test_fake_adapter_stamps_the_reporter_email` | reporter stamping (spec §9). |
| `test_issue_payload_carries_mandatory_fields_as_adf` | REST v3 payload shape: project/summary/ADF description; no label when category absent. |
| `test_issue_payload_maps_category_and_priority_when_present` | category → label, priority → Jira priority name. |
| `test_jira_adapter_creates_an_issue_and_builds_the_ticket` | posts to the right URL with basic auth and maps the response `key` to a `Ticket` + browse URL. |
| `test_email_map_records_and_returns_tickets_for_an_email` | persistence round-trip. |
| `test_email_map_isolates_by_reporter_email` | **isolation**: another email sees nothing and gets no hint the first exists. |
| `test_email_map_record_is_idempotent` | re-recording the same ticket doesn't duplicate. |
| `test_email_map_persists_across_connections` | survives a reopen (real SQLite file). |
| `test_confirm_and_create_creates_only_after_confirmation` | approval → ticket created and link persisted. |
| `test_declining_confirmation_creates_nothing` | **HITL**: decline → port never called, nothing persisted. |
| `test_confirm_is_shown_the_draft_details` | the confirmer actually sees the draft it approves. |
| `test_render_draft_shows_optional_fields_only_when_set` | optional category/priority render only when present. |
| `test_fake_adapter_lists_only_the_reporters_tickets_newest_first` | read path: `list_tickets_for` returns only this reporter's tickets, newest first. |
| `test_fake_adapter_read_isolates_by_reporter_and_hides_existence` | **isolation**: a different/unknown email both yield `[]`, indistinguishably. |
| `test_search_payload_scopes_jql_to_project_and_reporter` | the Jira read is scoped in the JQL itself (`reporter = email`). |
| `test_search_payload_escapes_quotes_so_email_cannot_inject_jql` | a crafted email stays a quoted value, not injectable JQL. |
| `test_jira_adapter_reads_live_status_and_comments_via_search` | read maps the search response to live status + comments. |
| `test_jira_adapter_read_returns_empty_for_no_matches` | no matches → `[]`. |
| `test_render_status_none_found_does_not_disclose_existence` | none-found message doesn't echo or confirm the email. |
| `test_render_status_single_ticket_shows_status_and_comments` | one ticket → status + comments shown. |
| `test_render_status_lists_multiple_tickets_for_selection` | multiple → brief numbered list to choose from. |
| `test_prompt_injection_cannot_enumerate_other_users_tickets` | **isolation under injection**: asserted email can't be widened; no `list_all` surface. |

## How to run

```bash
uv run pytest tests/test_ticketing.py -v
# just the human-in-the-loop guarantee:
uv run pytest tests/test_ticketing.py -k confirmation
```
