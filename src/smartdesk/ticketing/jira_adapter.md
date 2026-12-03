# `jira_adapter.py`

## Responsibility

Production `TicketingPort`: create a Jira Cloud issue via `POST /rest/api/3/issue`
(spec §2, §7.2) and read a reporter's tickets via `POST /rest/api/3/search` (spec §7.3).

## Public interface (the seam)

- `JiraAdapter(base_url, email, api_token, project_key, *, post=None)` —
  `create_ticket(draft) -> Ticket` and `list_tickets_for(email) -> list[Ticket]`.
- `issue_payload(project_key, draft) -> Json` — pure function building the create body.
- `search_payload(project_key, email) -> Json` — pure function building the reporter-scoped
  JQL search body.

## Why it's shaped this way

- **Payload building is pure** (`issue_payload`, `search_payload`), separated from the
  network call so request shapes are unit-tested without a live Jira.
- **The HTTP send is injected** (`post`, stdlib `urllib` by default), so a test drives the
  adapter end to end against a stub transport and asserts on url/auth/body.
- REST v3 wants the description as an **Atlassian Document Format** node, not a string —
  `_adf()` wraps it. `category` → a label; `priority` (when set) → the Jira priority name.
- **The read is scoped in the JQL itself** — `reporter = "<email>"` with the email quoted
  and its quotes escaped, so a crafted address can't break out into extra clauses (spec §9).
  The server can only ever return that reporter's issues; `_status_from_name` maps the live
  status and `_adf_text` flattens comment bodies.
- **Every call is resilient** (spec §10). The HTTP send has a 10s timeout, and each
  operation runs under [`call_jira`](../resilience.md): transient failures (timeout, dropped
  connection, 429, 5xx) are retried with backoff, and an exhausted or malformed-response
  failure becomes a `ServiceError` the conversation/CLI shows politely. The send *and* the
  response parsing run inside the wrapper, so a bad body degrades just like a network error.

## How to use

```python
adapter = JiraAdapter(base_url, email, api_token, project_key)
ticket = adapter.create_ticket(draft)       # -> Ticket(id="SD-42", url=".../browse/SD-42")
mine = adapter.list_tickets_for(my_email)   # -> [Ticket(...), ...] newest first
```

## How it's verified

[`tests/test_ticketing.py`](../../../tests/test_ticketing.py) — create payload shape (ADF,
mandatory fields, optional category/priority) and create via an injected transport; search
payload scoping + quote-escaping, and a read that maps live status and comments.
