# `ticketing/` — package

## Responsibility

The write/read seam to the external support platform. External systems sit behind
`TicketingPort` so tests and eval use an in-memory fake while production talks to Jira
(spec §1). The local `email → ticket` map persists the link that makes the read-side
single-email query path (spec §7.3, §9) meaningful.

## Modules

| File | Role |
|---|---|
| [`port.py`](port.md) | `TicketingPort` — the two capabilities the agent is granted: `create_ticket`, `list_tickets_for` |
| [`fake_adapter.py`](fake_adapter.md) | in-memory `TicketingPort` for tests/eval |
| [`jira_adapter.py`](jira_adapter.md) | Jira Cloud REST adapter (prod); `issue_payload`/`search_payload` are pure, tested builders |
| [`email_map.py`](email_map.md) | SQLite `email → ticket` map; strictly per-email lookups |

## Slice scope (T7 write, T8 read)

The **write path** (T7): collect a validated `TicketDraft`, confirm (HITL), create via the
port, return the id/link, and persist `email → ticket`. The HITL orchestration lives in
[`agent/escalate.py`](../agent/escalate.md).

The **read path** (T8): `list_tickets_for(email)` — the sole read capability — filtered by
exact reporter email in code (spec §9), with no enumeration surface. The fake filters its
recorded tickets; the Jira adapter searches for the Employee's `reporter:<email>` label
(the Service Account files every ticket, see ADR-0001) for live status and comments. The agent-side rendering lives in [`agent/status.py`](../agent/status.md).

## How it's verified

[`tests/test_ticketing.py`](../../../tests/test_ticketing.py) exercises both adapters (write
and read), the email map (isolation + persistence), the HITL flow, and the read-path
isolation under a prompt-injection attempt.
