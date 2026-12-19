# `fake_adapter.py`

## Responsibility

An in-memory `TicketingPort` for tests and eval — no network, fully deterministic.

## Public interface (the seam)

- `FakeTicketing(project_key="SD")` — implements `create_ticket(draft) -> Ticket`,
  `list_tickets_for(email) -> list[Ticket]`, and `add_comment(email, ticket_id, text)`,
  which appends the reply only when the ticket's stamped reporter is `email`.
- `.created: dict[str, tuple[Ticket, str]]` — created tickets keyed by id, each with its
  reporter email, so tests can inspect what was stored.

## Why it's shaped this way

Mints sequential `<PROJECT>-N` ids like a real Jira project, so tests assert on stable,
readable ids. It stamps the reporter email on every ticket (spec §9, "reporter stamping"),
which is what makes the read-side single-email filter meaningful: `list_tickets_for` is an
exact `reporter == email` scan over `created`, newest id first, so no other reporter's
tickets are reachable and an unknown email simply matches nothing.

## How it's verified

[`tests/test_ticketing.py`](../../../tests/test_ticketing.py) — sequential ids, link
presence, reporter stamping, and read-side filtering (newest-first, per-email isolation).
