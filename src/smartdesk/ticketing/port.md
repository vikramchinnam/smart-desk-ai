# `port.py`

## Responsibility

Defines `TicketingPort` — the one seam between the agent and the external support platform.
External systems sit behind this port so tests/eval run against a fake and alternative
backends drop in later (spec §1).

## Public interface (the seam)

- `TicketingPort` (Protocol) — `create_ticket(draft: TicketDraft) -> Ticket` and
  `list_tickets_for(email: str) -> list[Ticket]`.

## Why it's shaped this way

The agent needs exactly two capabilities — a write and a read — so the port exposes exactly
two. Nothing the agent (or an injected prompt) can reach lets it do more than create a
ticket from a validated draft or read back **one asserted email's** tickets. The read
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
