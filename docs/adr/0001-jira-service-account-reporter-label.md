# ADR-0001: Jira service account, with the employee recorded as a reporter label

- **Status:** Accepted
- **Date:** 2026-12-19

## Context

SmartDesk files Support Tickets in a Jira Software project (`SD`) using one API login. Two
facts from the live site shaped this decision:

1. **Jira's `reporter` is always that login.** Employees are identified only by a
   self-asserted email (spec §9) and are not Jira users. A Jira Software project can only set
   `reporter` to a licensed Jira user. So the original read path, JQL `reporter = "<email>"`,
   matched nothing for any Employee, and status lookups always came back empty.
2. **`POST /rest/api/3/search` has been removed** (it now returns `410 Gone`). Its replacement
   is `POST /rest/api/3/search/jql`.

The status flow is also the authorization boundary (spec §9): an Employee must only ever see
their own tickets, and that must hold under prompt injection.

## Decision

Treat the API login as a **Service Account** that files every ticket, and record the
Employee on the ticket itself:

- On create, add a label `reporter:<email>` (email lower-cased), plus a "Reported by:
  <email>" line in the description so people reading the ticket in Jira can see it.
- On read, search `project = "<key>" AND labels = "reporter:<email>"` via `/search/jql`.
  Labels match exactly, unlike text fields. The label value is a quoted, escaped JQL
  literal, so a crafted email can't inject query syntax.
- **Defence in depth:** the adapter re-checks every returned issue for the exact label in
  code, and drops any issue that doesn't carry it.

## Alternatives considered

- **Local `email → ticket` map (SQLite) as the read index.** It already exists, but a lost
  Docker volume or `tickets.db` would hide every Employee's tickets from status lookups.
  Jira itself should be the source of truth.
- **Jira Service Management project, raising requests "on behalf of" customers.** This makes
  the Employee the real reporter and gives them Jira email notifications. But it needs a new
  JSM project and a second API (the Service Desk API), and this site's `SD` project is Jira
  Software. Worth revisiting if Employees should get updates from Jira directly.
- **An "Employee Email" custom field.** It needs a Jira admin to create it. JQL text fields
  only support fuzzy matching (`~`), so isolation would rest entirely on the in-code filter.

## Consequences

- Anyone with edit rights in Jira can change a ticket's labels, and so change who sees it.
  Acceptable here: the trust boundary is SmartDesk's API surface, not the Jira UI.
- Tickets created in Jira by hand only show up in an Employee's status lookups if they carry
  the matching `reporter:` label.
- Jira's search index lags creation by a few seconds. To cover a status check right after
  creating a ticket, the adapter also fetches the keys it just created directly by key
  (immediately consistent), with the same label check. This memory lives in the adapter,
  and the API builds one adapter per chat session. So a *different* session checking within
  those few seconds can still miss a new ticket.
- Priority `Critical` maps to Jira's `Highest`. Unnamed workflow statuses (for example
  "Waiting for Customer") map by Jira status category: new → Open, in progress →
  In Progress, done → Resolved.
