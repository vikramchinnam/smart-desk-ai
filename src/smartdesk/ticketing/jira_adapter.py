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

# A JSON object sent to or received from Jira.
Json = dict[str, Any]
# A transport: (url, json_body, (email, token)) -> parsed JSON response.
Post = Callable[[str, Json, tuple[str, str]], Json]

_ISSUE_TYPE = "Task"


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
    with urlopen(request) as response:  # noqa: S310 — fixed https Jira base URL from config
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
        response = self._post(
            f"{self._base}/rest/api/3/issue", issue_payload(self._project, draft), self._auth
        )
        key = response["key"]
        # A freshly created issue is Open; surfacing its live status is the read path (T8).
        return Ticket(
            id=key,
            status=TicketStatus.OPEN,
            summary=draft.summary,
            url=f"{self._base}/browse/{key}",
        )
