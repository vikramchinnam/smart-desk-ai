# `jira_adapter.py`

## Responsibility

Production `TicketingPort`: create a Jira Cloud issue via `POST /rest/api/3/issue`
(spec §2, §7.2) and read an Employee's tickets via `POST /rest/api/3/search/jql`
(spec §7.3). The configured login is a **Service Account**. The Employee is recorded on each
issue as a `reporter:<email>` label, because Jira's own reporter is always the Service Account
([ADR-0001](../../../docs/adr/0001-jira-service-account-reporter-label.md)).

## Public interface (the seam)

- `JiraAdapter(base_url, email, api_token, project_key, *, post=None, get=None)` —
  `create_ticket(draft) -> Ticket` and `list_tickets_for(email) -> list[Ticket]`.
- `issue_payload(project_key, draft) -> Json` — pure function building the create body.
- `search_payload(project_key, email) -> Json` — pure function building the label-scoped
  JQL search body.
- `reporter_label(email) -> str` — the exact-match label, `reporter:<lower-cased email>`.
- `comment_payload(email, text) -> Json` — pure function building the add-comment body (ADF).
- `add_comment(email, ticket_id, text) -> bool` — reads the issue by key, and only if it
  carries the employee's reporter label posts `POST /rest/api/3/issue/{key}/comment`.

## Why it's shaped this way

- **Payload building is pure** (`issue_payload`, `search_payload`), separated from the
  network call so request shapes are unit-tested without a live Jira.
- **The HTTP send is injected** (`post`, stdlib `urllib` by default), so a test drives the
  adapter end to end against a stub transport and asserts on url/auth/body.
- REST v3 wants the description as an **Atlassian Document Format** node, not a string —
  `_adf()` wraps it, with a "Reported by: <email>" line after the description. Labels are
  the reporter label plus `category` when set. `priority` maps to the Jira priority name
  (`Critical` → `Highest`, since Jira has no Critical).
- **The read is scoped in the JQL itself**: `labels = "reporter:<email>"`, quoted and
  escaped, so a crafted address can't break out into extra clauses (spec §9). As a second
  check, every returned issue is re-checked for the exact label in code before it is
  returned. `_status_from_jira` maps the status by exact name, falling back to Jira's
  status category (new / indeterminate / done). `_adf_text` flattens comment bodies.
- **Jira search lags creation by a few seconds**, so a status check right after creating a
  ticket could miss it. The adapter remembers the keys it created for each reporter label
  (in process) and fetches any that search didn't return directly by key with
  `GET /rest/api/3/issue/{key}`, which is immediately consistent. Fetched issues get the same
  label check. A key is forgotten once search returns it, or if Jira says it was deleted
  (404). The read transport is injected as `get`, like `post`.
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
mandatory fields, reporter label, optional category/priority, Critical → Highest) and create
via an injected transport; search payload scoping, case-insensitivity and quote-escaping; a
read that maps live status (by name, then status category) and comments; and the in-code
drop of any issue that lacks the exact reporter label. A stub Jira with a lagging search index
covers the fetch-by-key path: a just-created ticket is found before search has it, is no
longer fetched once search does, is never fetched for another employee, and is skipped if
deleted or relabelled.
