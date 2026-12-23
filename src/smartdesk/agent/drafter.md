# `drafter.py`

## Responsibility

Turn the conversation into the fields the rubric asks a support ticket to have, so the
person who picks it up doesn't have to ask the same questions again.

## Public interface (the seam)

- `TicketDrafter` — protocol: `draft(issue, history) -> TicketFields`.
- `TicketFields` — `summary`, `description`, `category` (IT/HR or None), `priority`
  (Low/Medium/High/Critical or None), and a one-line `category_reason` / `priority_reason`.
- `OpenAITicketDrafter(api_key, model)` — one JSON-mode chat call (temperature 0), validated
  by `parse_fields`.
- `parse_fields(raw, issue)` — the model's JSON as fields; anything unusable falls back
  field by field (bad JSON: the whole plain draft; unknown category/priority: unset; a
  summary over 80 characters: cut).
- `fallback_fields(issue)` / `summarize(issue)` — the plain draft: the issue itself.
- Wired in `wiring.build_conversation` as `AgentDeps.drafter`; used by the `escalate` node.

## Why it's shaped this way

| Rubric field | How it is filled |
|---|---|
| Employee email (mandatory) | The session's, asked for if unknown. Never from the drafter. |
| Issue summary (mandatory, one-line title) | Drafted, at most 80 characters. |
| Issue description (mandatory, summarise the conversation, employee can add details) | Drafted from up to the last 8 messages; the form lets the employee edit and add. |
| Category (recommended, inferred IT/HR) | Drafted, with a reason. |
| Priority (optional, inferred or asked) | Drafted from impact (can't work: High, cosmetic: Low), with a reason; the employee can change it. |

- **A proposal, not a decision.** The draft is shown for review and nothing is created
  until the employee confirms (a click on the form or "yes"), so a wrong guess costs one
  change, not a wrong ticket.
- **The prompt forbids inventing details**, and the description must keep every specific
  the employee gave.
- **Drafting can't break escalation.** On an outage (`ServiceError`) the node uses the plain
  draft, and the trace records the step as handled (`fallback=plain`), not as a failure.

## How it's verified

[`tests/test_ticket_form.py`](../../../tests/test_ticket_form.md): parsing (well-formed,
unusable, unknown values, missing fields), the escalate node with a scripted drafter (all
fields and reasons on the draft, outage fallback), the form path (`submit_ticket`) and the
`/chat/ticket` endpoint. A live check against the real model is in `docs/DEMO.md`.
