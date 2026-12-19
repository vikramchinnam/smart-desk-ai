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
from urllib.request import Request, urlopen

from smartdesk.models import Ticket, TicketDraft, TicketStatus
from smartdesk.resilience import call_jira

# A JSON object sent to or received from Jira.
Json = dict[str, Any]
# A transport: (url, json_body, (email, token)) -> parsed JSON response.
Post = Callable[[str, Json, tuple[str, str]], Json]

_ISSUE_TYPE = "Task"
# Cap on a single Jira HTTP round-trip, so a hung connection surfaces as a retryable
# timeout rather than blocking a turn indefinitely (spec §10).
_HTTP_TIMEOUT = 10.0

# Our priorities → Jira's stock priority scheme (Highest/High/Medium/Low/Lowest).
_JIRA_PRIORITY = {"Critical": "Highest"}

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
    return {"jql": jql, "fields": ["summary", "status", "comment", "labels"]}


def _status_from_jira(status: Json) -> TicketStatus:
    """Map a Jira status onto :class:`TicketStatus`: exact name, else status category."""
    name = str(status.get("name", "")).strip().lower()
    for candidate in TicketStatus:
        if candidate.value.lower() == name:
            return candidate
    category = status.get("statusCategory", {}).get("key", "")
    return _STATUS_BY_CATEGORY.get(category, TicketStatus.OPEN)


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


def _urllib_post(url: str, body: Json, auth: tuple[str, str]) -> Json:
    import base64

    email, token = auth
    credentials = base64.b64encode(f"{email}:{token}".encode()).decode("ascii")
    request = Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Basic {credentials}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    with urlopen(request, timeout=_HTTP_TIMEOUT) as response:  # noqa: S310 — fixed https URL
        parsed: Json = json.loads(response.read().decode("utf-8"))
        return parsed


class JiraAdapter:
    """Create Jira Cloud issues on behalf of the agent (spec §2, §7.2)."""

    def __init__(
        self,
        base_url: str,
        email: str,
        api_token: str,
        project_key: str,
        *,
        post: Post | None = None,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._auth = (email, api_token)
        self._project = project_key
        self._post = post or _urllib_post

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
            )

        return call_jira(_create)

    def list_tickets_for(self, email: str) -> list[Ticket]:
        """Fetch this employee's tickets with live status via a label-scoped JQL search.

        The scope is the JQL built by :func:`search_payload` (exact ``reporter:<email>``
        label), and every returned issue is re-checked for that label in code before it is
        handed back, so no other employee's issue can leak through (spec §9). An unknown
        email matches nothing and yields an empty list, without revealing whether it exists.
        """
        label = reporter_label(email)

        def _search() -> list[Ticket]:
            response = self._post(
                f"{self._base}/rest/api/3/search/jql",
                search_payload(self._project, email),
                self._auth,
            )
            tickets: list[Ticket] = []
            for issue in response.get("issues", []):
                fields = issue.get("fields", {})
                if label not in fields.get("labels", []):
                    continue
                tickets.append(
                    Ticket(
                        id=issue["key"],
                        status=_status_from_jira(fields.get("status", {})),
                        summary=fields.get("summary", ""),
                        url=f"{self._base}/browse/{issue['key']}",
                        comments=_comment_texts(fields.get("comment", {})),
                    )
                )
            return tickets

        return call_jira(_search)
