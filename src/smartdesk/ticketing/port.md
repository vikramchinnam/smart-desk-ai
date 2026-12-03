# `port.py`

## Responsibility

Defines `TicketingPort` — the one seam between the agent and the external support platform.
External systems sit behind this port so tests/eval run against a fake and alternative
backends drop in later (spec §1).

## Public interface (the seam)

- `TicketingPort` (Protocol) — `create_ticket(draft: TicketDraft) -> Ticket`.

## Why it's shaped this way

The write path (spec §7.2) needs exactly one capability, so the port exposes exactly one.
Nothing the agent (or an injected prompt) can reach lets it do more than create a ticket
from a validated draft. The read path (`list_tickets_for`, spec §7.3) is deliberately
**absent** until T8 — and when it lands it stays a single-email query with no enumeration
surface, the in-code authorization boundary from spec §9.

The draft's mandatory fields are guaranteed by `TicketDraft` construction, so adapters may
assume `email`/`summary`/`description` are present and valid.

## Implementations

- [`fake_adapter.py`](fake_adapter.md) — in-memory, for tests and eval.
- [`jira_adapter.py`](jira_adapter.md) — Jira Cloud REST, for production.

## How it's verified

[`tests/test_ticketing.py`](../../../tests/test_ticketing.py) exercises both implementations
through this interface.
