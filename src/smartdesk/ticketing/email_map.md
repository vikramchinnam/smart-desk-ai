# `email_map.py`

## Responsibility

The local, persistent `email → ticket` map (spec §7.2, §9): records every created ticket
against its reporter email in SQLite, and answers "which tickets has this email raised?".

## Public interface (the seam)

- `EmailTicketMap(path=":memory:")`
- `.record(email, ticket) -> None` — idempotent; keyed by `(email, ticket_id)`.
- `.tickets_for(email) -> list[Ticket]` — this email's tickets, most recent first.
- `.close() -> None`

## Why it's shaped this way

This is the durable write-side mirror of the reporter→ticket link (spec §7.2). The agent's
read capability is `TicketingPort.list_tickets_for`; this map mirrors the same shape, so its
API is **strictly per-email** too: there is no "list everything" query to expose as a tool
(spec §9, single-email query path). An unknown email yields `[]` without disclosing whether
it exists (no cross-user leakage). Statuses returned here are the recorded values, not live.

`record` is idempotent (`INSERT OR REPLACE` on the composite key) so re-recording the same
ticket is a no-op. Ordering uses a stored monotonic `created` counter rather than a clock.

## How it's verified

[`tests/test_ticketing.py`](../../../tests/test_ticketing.py) — record/lookup, per-email
isolation, idempotent writes, and persistence across connections (`tmp_path`).
