"""Jira Cloud REST adapter for :class:`TicketingPort` (spec §7.2).

Creates an issue via ``POST /rest/api/3/issue`` with HTTP basic auth (account email + API
token). The payload is built by :func:`issue_payload`, a pure function kept separate from
the network call so the request shape can be unit-tested without a live Jira. The actual
HTTP send is injected as ``post`` (stdlib ``urllib`` by default), so tests drive the
adapter end to end against a stub transport.

Jira REST v3 takes the description as an Atlassian Document Format (ADF) node, not a plain
string; :func:`_adf` wraps the text. The employee's ``category`` becomes a label and
``priority`` (when given) maps to the Jira priority name.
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


def _adf(text: str) -> Json:
    """Wrap plain text as a minimal Atlassian Document Format paragraph (REST v3)."""
    return {
        "type": "doc",
        "version": 1,
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}],
    }


def issue_payload(project_key: str, draft: TicketDraft) -> Json:
    """Build the ``fields`` body for a Jira create-issue request from a draft."""
    fields: Json = {
        "project": {"key": project_key},
        "summary": draft.summary,
        "description": _adf(draft.description),
        "issuetype": {"name": _ISSUE_TYPE},
    }
    if draft.category is not None:
        fields["labels"] = [draft.category.value]
    if draft.priority is not None:
        fields["priority"] = {"name": draft.priority.value}
    return {"fields": fields}


def search_payload(project_key: str, email: str) -> Json:
    """Build a reporter-scoped JQL search body for the read path (spec §7.3, §9).

    The JQL pins ``reporter`` to the asserted ``email`` and the project, so the server can
    only ever return that reporter's tickets — the single-email query boundary is in the
    JQL itself, not in any agent-visible instruction. ``email`` is passed as a bound JQL
    string literal (quotes escaped) so it is a value, never injectable query syntax.
    """
    safe = email.replace("\\", "\\\\").replace('"', '\\"')
    jql = f'project = "{project_key}" AND reporter = "{safe}" ORDER BY created DESC'
    return {"jql": jql, "fields": ["summary", "status", "comment"]}


def _status_from_name(name: str) -> TicketStatus:
    """Map a Jira status name onto :class:`TicketStatus`, defaulting to OPEN."""
    for status in TicketStatus:
        if status.value.lower() == name.strip().lower():
            return status
    return TicketStatus.OPEN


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
        """Fetch this reporter's tickets with live status via a reporter-scoped JQL search.

        The scope is the JQL built by :func:`search_payload` (``reporter = email``), so the
        server never returns another reporter's issues (spec §9). An unknown email matches
        nothing and yields an empty list — no disclosure of whether it exists.
        """

        def _search() -> list[Ticket]:
            response = self._post(
                f"{self._base}/rest/api/3/search", search_payload(self._project, email), self._auth
            )
            tickets: list[Ticket] = []
            for issue in response.get("issues", []):
                fields = issue.get("fields", {})
                tickets.append(
                    Ticket(
                        id=issue["key"],
                        status=_status_from_name(fields.get("status", {}).get("name", "")),
                        summary=fields.get("summary", ""),
                        url=f"{self._base}/browse/{issue['key']}",
                        comments=_comment_texts(fields.get("comment", {})),
                    )
                )
            return tickets

        return call_jira(_search)
