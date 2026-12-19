# `port.py`

## Responsibility

Defines `TicketingPort` — the one seam between the agent and the external support platform.
External systems sit behind this port so tests/eval run against a fake and alternative
backends drop in later (spec §1).

## Public interface (the seam)

- `TicketingPort` (Protocol) — `create_ticket(draft: TicketDraft) -> Ticket`,
  `list_tickets_for(email: str) -> list[Ticket]`, and
  `add_comment(email: str, ticket_id: str, text: str) -> bool`.
- `employee_reply(email, text) -> str` — how a reply reads on the ticket:
  `Reply from <email>: <text>`.

## Why it's shaped this way

The agent needs exactly three capabilities, so the port exposes exactly three: create a
ticket from a validated draft, read back **one asserted email's** tickets, and add that
employee's reply to **one of their own** tickets. `add_comment` checks ownership in code
and returns False, writing nothing, for a ticket that is missing or someone else's (without
saying which). The read
(`list_tickets_for`, spec §7.3) is the in-code authorization boundary from spec §9: it is
filtered by exact reporter email, and there is no `list_all` / enumeration operation on the
port, so no prompt can widen the scope beyond the asserted email.

The draft's mandatory fields are guaranteed by `TicketDraft` construction, so adapters may
assume `email`/`summary`/`description` are present and valid.

## Implementations

- [`fake_adapter.py`](fake_adapter.md) — in-memory, for tests and eval.
- [`jira_adapter.py`](jira_adapter.md) — Jira Cloud REST, for production.

## How it's verified

[`tests/test_ticketing.py`](../../../tests/test_ticketing.py) exercises both implementations
through this interface.
