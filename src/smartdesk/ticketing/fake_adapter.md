# `fake_adapter.py`

## Responsibility

An in-memory `TicketingPort` for tests and eval — no network, fully deterministic.

## Public interface (the seam)

- `FakeTicketing(project_key="SD")` — implements `create_ticket(draft) -> Ticket`.
- `.created: dict[str, tuple[Ticket, str]]` — created tickets keyed by id, each with its
  reporter email, so tests (and the future read path) can inspect what was stored.

## Why it's shaped this way

Mints sequential `<PROJECT>-N` ids like a real Jira project, so tests assert on stable,
readable ids. It stamps the reporter email on every ticket (spec §9, "reporter stamping"),
which is what makes the read-side single-email filter meaningful.

## How it's verified

[`tests/test_ticketing.py`](../../../tests/test_ticketing.py) — sequential ids, link
presence, and reporter stamping.
