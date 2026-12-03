# `ticketing/` — package

## Responsibility

The write/read seam to the external support platform. External systems sit behind
`TicketingPort` so tests and eval use an in-memory fake while production talks to Jira
(spec §1). The local `email → ticket` map persists the link that makes the read-side
single-email query path (spec §7.3, §9) meaningful.

## Modules

| File | Role |
|---|---|
| [`port.py`](port.md) | `TicketingPort` — the one capability the agent is granted: `create_ticket` |
| [`fake_adapter.py`](fake_adapter.md) | in-memory `TicketingPort` for tests/eval |
| [`jira_adapter.py`](jira_adapter.md) | Jira Cloud REST adapter (prod); `issue_payload` is a pure, tested builder |
| [`email_map.py`](email_map.md) | SQLite `email → ticket` map; strictly per-email lookups |

## Slice scope (T7)

This slice is the **write path**: collect a validated `TicketDraft`, confirm (HITL), create
via the port, return the id/link, and persist `email → ticket`. The read path
(`list_tickets_for`) lands in T8 and stays a single-email query with no enumeration surface.
The HITL orchestration lives in [`agent/escalate.py`](../agent/escalate.md).

## How it's verified

[`tests/test_ticketing.py`](../../../tests/test_ticketing.py) exercises both adapters, the
email map (isolation + persistence), and the HITL flow.
