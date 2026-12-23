"""Ticket drafter: turn the conversation into the fields a support ticket needs.

The rubric's ticket has an employee email (asked for separately), a **short one-line
summary**, a **description that summarises the conversation**, a **category** (IT or HR,
inferred) and an optional **priority**. Copying the employee's question into both summary
and description meets none of those well, so one constrained model call writes them, with a
one-line reason for the category and priority so the employee can see why and change them.

The draft is only a proposal: it is shown for review (as a form in the console, as text in
the CLI) and nothing is created until the employee confirms. If the model is unavailable or
returns something unusable, :func:`fallback_fields` gives the plain draft instead, so
escalation never breaks because drafting did.
"""

from __future__ import annotations

import json
from typing import Protocol, TypeVar

from pydantic import BaseModel, Field, ValidationError

from smartdesk.models import Category, Priority
from smartdesk.resilience import OPENAI_TIMEOUT_SECONDS, call_openai, openai_client

_E = TypeVar("_E", Category, Priority)

SUMMARY_LIMIT = 80
_HISTORY_TURNS = 8  # messages of context: enough for the issue and any details given

DRAFT_SYSTEM_PROMPT = f"""\
You draft IT/HR help-desk tickets for NovaTech employees. The assistant could not answer \
the employee's issue from the knowledge base, so a human will pick up this ticket.

Return JSON with exactly these keys:
- "summary": a short title for the issue, at most {SUMMARY_LIMIT} characters, no trailing \
full stop (e.g. "Monitor flickering on desk setup", "Unable to connect to VPN from home").
- "description": 2-4 sentences in the third person summarising what the employee reported, \
every specific detail they gave (device, error text, when it started, what they tried), and \
that the knowledge base had no answer. Never invent details that were not said.
- "category": "IT" for technology (devices, accounts, software, network, access) or "HR" \
for people matters (leave, pay, benefits, policies, onboarding, conduct).
- "category_reason": one short phrase saying why.
- "priority": "Low", "Medium", "High" or "Critical". Critical: many people or security/data \
at risk, or the employee cannot work at all with a deadline. High: the employee cannot do \
their main work. Medium: work is impaired but possible. Low: a question, cosmetic issue or \
no impact. When unsure, choose Medium.
- "priority_reason": one short phrase saying why.
"""


class TicketFields(BaseModel):
    """The drafted ticket fields (the email comes from the session, not the drafter)."""

    summary: str = Field(min_length=1)
    description: str = Field(min_length=1)
    category: Category | None = None
    priority: Priority | None = None
    category_reason: str = ""
    priority_reason: str = ""


class TicketDrafter(Protocol):
    """Writes ticket fields for ``issue`` from the conversation so far."""

    def draft(self, issue: str, history: list[tuple[str, str]]) -> TicketFields: ...


def summarize(issue: str, limit: int = SUMMARY_LIMIT) -> str:
    """A one-line summary: the first line of the issue, truncated."""
    first_line = issue.strip().splitlines()[0] if issue.strip() else issue.strip()
    return first_line if len(first_line) <= limit else first_line[: limit - 1].rstrip() + "…"


def fallback_fields(issue: str) -> TicketFields:
    """The plain draft used when the drafter is unavailable: the issue itself, no inference."""
    return TicketFields(summary=summarize(issue), description=issue.strip() or issue)


class OpenAITicketDrafter:
    """Production drafter: one JSON-mode chat call, validated before use."""

    def __init__(
        self, api_key: str, model: str = "gpt-4o-mini", *, timeout: float = OPENAI_TIMEOUT_SECONDS
    ) -> None:
        self._client = openai_client(api_key, timeout=timeout)
        self._model = model

    def draft(self, issue: str, history: list[tuple[str, str]]) -> TicketFields:
        response = call_openai(
            lambda: self._client.chat.completions.create(
                model=self._model,
                temperature=0,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": DRAFT_SYSTEM_PROMPT},
                    {"role": "user", "content": _prompt(issue, history)},
                ],
            ),
            part="drafter",
        )
        return parse_fields(response.choices[0].message.content or "", issue)


def parse_fields(raw: str, issue: str) -> TicketFields:
    """The model's JSON as ticket fields; anything unusable falls back field by field."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return fallback_fields(issue)
    if not isinstance(data, dict):
        return fallback_fields(issue)
    plain = fallback_fields(issue)
    summary = str(data.get("summary") or "").strip().rstrip(".") or plain.summary
    try:
        return TicketFields(
            summary=summarize(summary),
            description=str(data.get("description") or "").strip() or plain.description,
            category=_enum(Category, data.get("category")),
            priority=_enum(Priority, data.get("priority")),
            category_reason=str(data.get("category_reason") or "").strip(),
            priority_reason=str(data.get("priority_reason") or "").strip(),
        )
    except ValidationError:
        return plain


def _enum(kind: type[_E], value: object) -> _E | None:
    """``value`` as a member of ``kind``, matched case-insensitively, or None."""
    text = str(value or "").strip().casefold()
    return next((member for member in kind if member.value.casefold() == text), None)


def _prompt(issue: str, history: list[tuple[str, str]]) -> str:
    recent = "\n".join(f"{role}: {text}" for role, text in history[-_HISTORY_TURNS:])
    context = f"Conversation so far:\n{recent}\n\n" if recent else ""
    return f"{context}The issue to raise a ticket for:\n{issue}"
