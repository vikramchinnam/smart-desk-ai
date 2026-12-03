# `jira_adapter.py`

## Responsibility

Production `TicketingPort`: create a Jira Cloud issue via `POST /rest/api/3/issue`
(spec §2, §7.2).

## Public interface (the seam)

- `JiraAdapter(base_url, email, api_token, project_key, *, post=None)` —
  `create_ticket(draft) -> Ticket`.
- `issue_payload(project_key, draft) -> Json` — pure function building the request body.

## Why it's shaped this way

- **Payload building is a pure function** (`issue_payload`), separated from the network
  call so the request shape is unit-tested without a live Jira.
- **The HTTP send is injected** (`post`, stdlib `urllib` by default), so a test drives the
  adapter end to end against a stub transport and asserts on url/auth/body.
- REST v3 wants the description as an **Atlassian Document Format** node, not a string —
  `_adf()` wraps it. `category` → a label; `priority` (when set) → the Jira priority name.
  A freshly created issue is reported as `Open`; surfacing its live status is the read
  path (T8).

## How to use

```python
adapter = JiraAdapter(base_url, email, api_token, project_key)
ticket = adapter.create_ticket(draft)  # -> Ticket(id="SD-42", url=".../browse/SD-42")
```

## How it's verified

[`tests/test_ticketing.py`](../../../tests/test_ticketing.py) — payload shape (ADF,
mandatory fields, optional category/priority) and a create via an injected transport.
