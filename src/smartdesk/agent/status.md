# `status.py`

## Responsibility

Report the Support Tickets an Employee has raised (spec §7.3), scoped **strictly** to the
asserted email, and render the result for the Employee.

## Public interface (the seam)

- `lookup_tickets(email, port) -> list[Ticket]` — the sole read capability handed to the
  agent; forwards to `TicketingPort.list_tickets_for(email)`.
- `render_status(email, tickets) -> str` — the non-disclosing none-found message, a single
  ticket's detail, or a brief multi-ticket list to choose from.
- `render_ticket_detail(ticket) -> str` — one ticket's live status, link, and comments.
  When there are comments it ends with `REPLY_HINT`, telling the employee they can answer
  the support team right in the chat.

## Why it's shaped this way

The authorization boundary (spec §9) lives in the one filtered-by-reporter call on the
port; `lookup_tickets` is a thin forward that adds no way around it, and the agent is given
no enumeration surface. So a prompt-injection attempt to list another Employee's tickets
has nothing to reach: an injected instruction smuggled into the asserted email is just a
non-matching reporter string.

Rendering is pure and separate from the lookup so both the "list briefly, let the Employee
choose" case and the none-found wording are testable without a backend. The none-found
message is phrased identically whether the email is unknown or simply has no tickets, so it
never discloses whether an email exists (no cross-user leakage). Interactive selection
across turns belongs to the LangGraph conversation (§7.4); here a single-email lookup yields
either a brief list or a single ticket's detail.

## How it's verified

[`tests/test_ticketing.py`](../../../tests/test_ticketing.py) — multi-ticket listing,
single-ticket detail (status + comments), the non-disclosing none-found message, and the
prompt-injection isolation test (an asserted email cannot be widened to another reporter).
