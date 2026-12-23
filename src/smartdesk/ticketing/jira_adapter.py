"""Jira Cloud REST adapter for :class:`TicketingPort` (spec §7.2).

Creates an issue via ``POST /rest/api/3/issue`` with HTTP basic auth (account email + API
token). The payload is built by :func:`issue_payload`, a pure function kept separate from
the network call so the request shape can be unit-tested without a live Jira. The actual
HTTP send is injected as ``post`` (stdlib ``urllib`` by default), so tests drive the
adapter end to end against a stub transport.

Jira REST v3 takes the description as an Atlassian Document Format (ADF) node, not a plain
string; :func:`_adf` wraps the text. The employee's ``category`` becomes a label and
``priority`` (when given) maps to the Jira priority name.

**Service-account identity.** The configured Jira login is a service account that files
every issue, so Jira's own ``reporter`` is always that account. Employees aren't Jira users,
so the employee is recorded on the issue itself: an exact-match ``reporter:<email>`` label
(what the read path searches on) plus a "Reported by" line in the description. Emails are
lower-cased so a lookup isn't case sensitive.
See ``docs/adr/0001-jira-service-account-reporter-label.md``.
"""

import json
from collections.abc import Callable
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from smartdesk.models import Category, Priority, Ticket, TicketDraft, TicketStatus
from smartdesk.resilience import call_jira
from smartdesk.ticketing.port import employee_reply

# A JSON object sent to or received from Jira.
Json = dict[str, Any]
# A transport: (url, json_body, (email, token)) -> parsed JSON response.
Post = Callable[[str, Json, tuple[str, str]], Json]
# A read transport: (url, (email, token)) -> parsed JSON response.
Get = Callable[[str, tuple[str, str]], Json]

_ISSUE_TYPE = "Task"
# Cap on a single Jira HTTP round-trip, so a hung connection surfaces as a retryable
# timeout rather than blocking a turn indefinitely (spec §10).
_HTTP_TIMEOUT = 10.0

# Our priorities → Jira's stock priority scheme (Highest/High/Medium/Low/Lowest).
_JIRA_PRIORITY = {"Critical": "Highest"}
# ...and back, for reading tickets (Lowest has no counterpart of ours: shown as Low).
_FROM_JIRA_PRIORITY = {"highest": Priority.CRITICAL, "lowest": Priority.LOW}

# Fallback for workflow statuses we don't name (e.g. "To Do", "Waiting for Customer",
# "Done"): Jira's fixed status categories.
_STATUS_BY_CATEGORY = {
    "new": TicketStatus.OPEN,
    "indeterminate": TicketStatus.IN_PROGRESS,
    "done": TicketStatus.RESOLVED,
}


def reporter_label(email: str) -> str:
    """The exact-match Jira label that records which employee a ticket belongs to."""
    return f"reporter:{email.strip().lower()}"


def _adf(*paragraphs: str) -> Json:
    """Wrap plain-text paragraphs as a minimal Atlassian Document Format doc (REST v3)."""
    return {
        "type": "doc",
        "version": 1,
        "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": text}]}
            for text in paragraphs
        ],
    }


def issue_payload(project_key: str, draft: TicketDraft) -> Json:
    """Build the ``fields`` body for a Jira create-issue request from a draft."""
    labels = [reporter_label(draft.email)]
    if draft.category is not None:
        labels.append(draft.category.value)
    fields: Json = {
        "project": {"key": project_key},
        "summary": draft.summary,
        "description": _adf(draft.description, f"Reported by: {draft.email}"),
        "issuetype": {"name": _ISSUE_TYPE},
        "labels": labels,
    }
    if draft.priority is not None:
        name = draft.priority.value
        fields["priority"] = {"name": _JIRA_PRIORITY.get(name, name)}
    return {"fields": fields}


def search_payload(project_key: str, email: str) -> Json:
    """Build a reporter-scoped JQL search body for the read path (spec §7.3, §9).

    The JQL pins the project and the exact ``reporter:<email>`` label, so the server only
    returns that employee's tickets: the single-email boundary is in the query, not in any
    agent-visible instruction. The label is a quoted JQL string literal (quotes and
    backslashes escaped), so a crafted "email" stays a value and can't inject query syntax.
    """
    safe = reporter_label(email).replace("\\", "\\\\").replace('"', '\\"')
    jql = f'project = "{project_key}" AND labels = "{safe}" ORDER BY created DESC'
    return {"jql": jql, "fields": ["summary", "status", "comment", "labels", "priority"]}


def comment_payload(email: str, text: str) -> Json:
    """Build the body for adding the employee's reply as a Jira comment (REST v3, ADF)."""
    return {"body": _adf(employee_reply(email, text))}


def _status_from_jira(status: Json) -> TicketStatus:
    """Map a Jira status onto :class:`TicketStatus`: exact name, else status category."""
    name = str(status.get("name", "")).strip().lower()
    for candidate in TicketStatus:
        if candidate.value.lower() == name:
            return candidate
    category = status.get("statusCategory", {}).get("key", "")
    return _STATUS_BY_CATEGORY.get(category, TicketStatus.OPEN)


def _category_from_labels(labels: list[str]) -> Category | None:
    """The IT/HR category recorded as a label at creation, if any."""
    return next((c for c in Category if c.value in labels), None)


def _priority_from_jira(priority: Json | None) -> Priority | None:
    """Jira's priority name as ours (Highest is Critical), or None if unset or unknown."""
    name = str((priority or {}).get("name", "")).strip().lower()
    if name in _FROM_JIRA_PRIORITY:
        return _FROM_JIRA_PRIORITY[name]
    return next((p for p in Priority if p.value.lower() == name), None)


def _comment_texts(comment_field: Json) -> list[str]:
    """Flatten a Jira ``comment`` field's ADF bodies to plain text, best effort."""
    texts: list[str] = []
    for comment in comment_field.get("comments", []):
        body = comment.get("body")
        if isinstance(body, str):  # REST v2-style plain string
            texts.append(body)
        elif isinstance(body, dict):  # REST v3 ADF document
            texts.append(_adf_text(body))
    return [t for t in texts if t]


def _adf_text(node: Json) -> str:
    """Recursively concatenate the ``text`` leaves of an ADF node."""
    if node.get("type") == "text":
        return str(node.get("text", ""))
    return "".join(_adf_text(child) for child in node.get("content", []))


def _send(url: str, auth: tuple[str, str], body: Json | None = None) -> Json:
    """One JSON HTTP round-trip with basic auth: POST when ``body`` is given, else GET."""
    import base64

    email, token = auth
    credentials = base64.b64encode(f"{email}:{token}".encode()).decode("ascii")
    request = Request(
        url,
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        method="POST" if body is not None else "GET",
        headers={
            "Authorization": f"Basic {credentials}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    with urlopen(request, timeout=_HTTP_TIMEOUT) as response:  # noqa: S310 — fixed https URL
        parsed: Json = json.loads(response.read().decode("utf-8"))
        return parsed


def _urllib_post(url: str, body: Json, auth: tuple[str, str]) -> Json:
    return _send(url, auth, body)


def _urllib_get(url: str, auth: tuple[str, str]) -> Json:
    return _send(url, auth)


class JiraAdapter:
    """Create Jira Cloud issues on behalf of the agent (spec §2, §7.2).

    Jira's search index lags issue creation by a few seconds, so a status check right after
    a ticket is created could miss it. The adapter therefore remembers the keys it created
    for each reporter label (in process) and fetches any the search didn't return directly
    by key, which is immediately consistent. A key is forgotten once search returns it.
    """

    def __init__(
        self,
        base_url: str,
        email: str,
        api_token: str,
        project_key: str,
        *,
        post: Post | None = None,
        get: Get | None = None,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._auth = (email, api_token)
        self._project = project_key
        self._post = post or _urllib_post
        self._get = get or _urllib_get
        # reporter label -> keys created by this adapter that search may not return yet.
        self._recent: dict[str, list[str]] = {}

    def create_ticket(self, draft: TicketDraft) -> Ticket:
        # The whole operation (send + read the response) runs under call_jira, so a network
        # failure *and* a malformed response body both degrade politely (spec §10).
        def _create() -> Ticket:
            response = self._post(
                f"{self._base}/rest/api/3/issue", issue_payload(self._project, draft), self._auth
            )
            key = response["key"]
            return Ticket(
                id=key,
                status=TicketStatus.OPEN,
                summary=draft.summary,
                url=f"{self._base}/browse/{key}",
                category=draft.category,
                priority=draft.priority,
            )

        ticket = call_jira(_create)
        self._recent.setdefault(reporter_label(draft.email), []).append(ticket.id)
        return ticket

    def list_tickets_for(self, email: str) -> list[Ticket]:
        """Fetch this employee's tickets with live status via a label-scoped JQL search.

        The scope is the JQL built by :func:`search_payload` (exact ``reporter:<email>``
        label), and every issue, whether from search or fetched by key, is re-checked for
        that label in code before it is handed back, so no other employee's issue can leak
        through (spec §9). An unknown email matches nothing and yields an empty list,
        without revealing whether it exists.
        """
        label = reporter_label(email)

        def _search() -> list[Ticket]:
            response = self._post(
                f"{self._base}/rest/api/3/search/jql",
                search_payload(self._project, email),
                self._auth,
            )
            found = [
                self._ticket(issue)
                for issue in response.get("issues", [])
                if _has_label(issue, label)
            ]
            found_ids = {t.id for t in found}
            pending = [k for k in self._recent.get(label, []) if k not in found_ids]
            self._recent[label] = pending
            unindexed = [t for k in reversed(pending) if (t := self._fetch(k, label))]
            return unindexed + found

        return call_jira(_search)

    def add_comment(self, email: str, ticket_id: str, text: str) -> bool:
        """Post the employee's reply on their own ticket (spec §9 ownership, checked in code).

        The ticket is read by key first (immediately consistent) and must carry the
        employee's reporter label. Otherwise nothing is posted and False is returned, the
        same answer whether the ticket is missing or someone else's.
        """
        label = reporter_label(email)

        def _comment() -> bool:
            if self._fetch(ticket_id, label) is None:
                return False
            self._post(
                f"{self._base}/rest/api/3/issue/{ticket_id}/comment",
                comment_payload(email, text),
                self._auth,
            )
            return True

        return call_jira(_comment)

    def _fetch(self, key: str, label: str) -> Ticket | None:
        """Read one issue by key; None if it was deleted or no longer carries ``label``."""
        fields = ",".join(search_payload(self._project, "")["fields"])
        try:
            issue = self._get(f"{self._base}/rest/api/3/issue/{key}?fields={fields}", self._auth)
        except HTTPError as error:
            if error.code == 404:
                self._recent[label] = [k for k in self._recent.get(label, []) if k != key]
                return None
            raise
        return self._ticket(issue) if _has_label(issue, label) else None

    def _ticket(self, issue: Json) -> Ticket:
        fields = issue.get("fields", {})
        return Ticket(
            id=issue["key"],
            status=_status_from_jira(fields.get("status", {})),
            summary=fields.get("summary", ""),
            url=f"{self._base}/browse/{issue['key']}",
            comments=_comment_texts(fields.get("comment", {})),
            category=_category_from_labels(fields.get("labels", [])),
            priority=_priority_from_jira(fields.get("priority")),
        )


def _has_label(issue: Json, label: str) -> bool:
    return label in issue.get("fields", {}).get("labels", [])
