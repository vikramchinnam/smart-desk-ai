"""The ticket drafter and the ticket form: rubric fields filled in, confirmed by a click.

Offline: the drafter's parsing is tested on raw model output, and the conversation and the
``/chat/ticket`` endpoint run the real graph with a scripted classifier, a scripted drafter
and a recording fake ticketing system.
"""

import json

import pytest
from fastapi.testclient import TestClient

from smartdesk.agent.conversation import Conversation, NoDraftError, TicketEdits
from smartdesk.agent.drafter import SUMMARY_LIMIT, TicketFields, fallback_fields, parse_fields
from smartdesk.agent.intents import Intent
from smartdesk.agent.nodes import AgentDeps
from smartdesk.api.main import create_app
from smartdesk.models import Category, Priority, RetrievedChunk, Ticket, TicketDraft
from smartdesk.resilience import ServiceError
from smartdesk.ticketing.email_map import EmailTicketMap
from smartdesk.ticketing.fake_adapter import FakeTicketing

_EMAIL = "arjun.mehta@novatech.example"
_ISSUE = "My monitor keeps flickering, how do I fix it?"
_FIELDS = TicketFields(
    summary="Monitor flickering",
    description="The employee reports their monitor keeps flickering. The KB had no fix.",
    category=Category.IT,
    priority=Priority.MEDIUM,
    category_reason="hardware fault",
    priority_reason="work is impaired but possible",
)


# -- parsing the model's draft -------------------------------------------------------------


def test_a_well_formed_draft_is_used_as_written() -> None:
    raw = json.dumps(
        {
            "summary": "Monitor flickering on desk setup.",
            "description": "The employee's monitor flickers.",
            "category": "it",
            "priority": "HIGH",
            "category_reason": "hardware",
            "priority_reason": "can't work",
        }
    )
    fields = parse_fields(raw, _ISSUE)
    assert fields.summary == "Monitor flickering on desk setup"  # trailing full stop dropped
    assert (fields.category, fields.priority) == (Category.IT, Priority.HIGH)  # any case
    assert (fields.category_reason, fields.priority_reason) == ("hardware", "can't work")


def test_unusable_output_falls_back_to_the_plain_draft() -> None:
    assert parse_fields("not json", _ISSUE) == fallback_fields(_ISSUE)
    assert parse_fields("[1, 2]", _ISSUE) == fallback_fields(_ISSUE)


def test_unknown_values_are_left_unset_and_long_summaries_are_cut() -> None:
    raw = json.dumps(
        {"summary": "x" * 200, "description": "d", "category": "Legal", "priority": "urgent"}
    )
    fields = parse_fields(raw, _ISSUE)
    assert len(fields.summary) == SUMMARY_LIMIT and fields.summary.endswith("…")
    assert fields.category is None and fields.priority is None


def test_missing_summary_or_description_use_the_issue() -> None:
    fields = parse_fields(json.dumps({"category": "HR"}), _ISSUE)
    assert fields.summary == _ISSUE and fields.description == _ISSUE
    assert fields.category is Category.HR


# -- through the conversation --------------------------------------------------------------


class _Classifier:
    def __init__(self, *intents: Intent) -> None:
        self._intents = list(intents)

    def classify(self, message: str, history: list[tuple[str, str]]) -> Intent:
        return self._intents.pop(0) if self._intents else Intent.ESCALATE


class _Drafter:
    def __init__(self, fields: TicketFields | None = None, down: bool = False) -> None:
        self.calls: list[tuple[str, list[tuple[str, str]]]] = []
        self._fields, self._down = fields or _FIELDS, down

    def draft(self, issue: str, history: list[tuple[str, str]]) -> TicketFields:
        self.calls.append((issue, list(history)))
        if self._down:
            raise ServiceError("The assistant model is unavailable.", service="openai")
        return self._fields


class _Recording(FakeTicketing):
    def __init__(self, down: bool = False) -> None:
        super().__init__()
        self.drafts: list[TicketDraft] = []
        self.down = down

    def create_ticket(self, draft: TicketDraft) -> Ticket:
        if self.down:
            raise ServiceError("The ticketing system is unavailable.", service="ticketing")
        self.drafts.append(draft)
        return super().create_ticket(draft)


class _NoRetriever:
    def retrieve(self, question: str, k: int = 5) -> list[RetrievedChunk]:
        return []


class _NoAnswerer:
    def generate(self, question: str, chunks: list[RetrievedChunk]) -> str:
        raise AssertionError("not called")


def _conversation(drafter: _Drafter | None, port: _Recording) -> Conversation:
    deps = AgentDeps(
        retriever=_NoRetriever(),
        answerer=_NoAnswerer(),
        port=port,
        email_map=EmailTicketMap(":memory:"),
        classifier=_Classifier(),
        drafter=drafter,
    )
    return Conversation(deps)


def _drafted(drafter: _Drafter | None = None, port: _Recording | None = None) -> Conversation:
    convo = _conversation(drafter or _Drafter(), port or _Recording())
    reply = convo.send(f"I'm {_EMAIL}. {_ISSUE} Please raise a ticket.")
    assert reply.ticket_draft is not None
    return convo


def test_the_draft_carries_every_rubric_field_and_why_they_were_inferred() -> None:
    drafter = _Drafter()
    convo = _conversation(drafter, _Recording())
    reply = convo.send(f"I'm {_EMAIL}. {_ISSUE} Please raise a ticket.")

    draft = reply.ticket_draft
    assert draft is not None
    assert (draft.email, draft.summary) == (_EMAIL, "Monitor flickering")
    assert (draft.category, draft.priority) == (Category.IT, Priority.MEDIUM)
    assert reply.draft_reasons == {
        "category": "hardware fault",
        "priority": "work is impaired but possible",
    }
    for line in ("Summary:     Monitor flickering", "Category:    IT", "Priority:    Medium"):
        assert line in reply.text  # the chat/CLI text shows them too
    assert ("assistant_model", "draft") in [(e.component, e.action) for e in reply.trace]


def test_a_drafter_outage_still_offers_the_plain_draft() -> None:
    convo = _conversation(_Drafter(down=True), _Recording())
    reply = convo.send(f"I'm {_EMAIL}. {_ISSUE}")

    assert reply.ticket_draft is not None
    assert reply.ticket_draft.category is None and reply.ticket_draft.priority is None
    draft_step = next(e for e in reply.trace if e.action == "draft")
    assert draft_step.ok and "fallback=plain" in draft_step.detail  # handled, not degraded


def test_submitting_the_form_creates_the_ticket_with_the_edits() -> None:
    port = _Recording()
    convo = _drafted(port=port)
    edits = TicketEdits(
        summary="Monitor flickers when docked",
        description="Flickers only on the Dell dock since Monday.",
        category=Category.IT,
        priority=Priority.HIGH,
    )
    reply = convo.submit_ticket(edits)

    [sent] = port.drafts
    assert sent.email == _EMAIL  # the reporter is always the session's
    assert (sent.summary, sent.priority) == ("Monitor flickers when docked", Priority.HIGH)
    assert reply.text.startswith("Done — I've created ticket SD-1")
    assert reply.ticket_draft is None  # nothing left to confirm
    assert [(e.component, e.action, e.detail) for e in reply.trace] == [
        ("router", "route", "confirm  via=form"),
        ("ticketing", "create", f"SD-1  on_behalf={_EMAIL}"),
    ]
    with pytest.raises(NoDraftError):
        convo.submit_ticket(edits)  # a second click can't create a duplicate


def test_cancelling_the_form_creates_nothing() -> None:
    port = _Recording()
    convo = _drafted(port=port)
    reply = convo.submit_ticket(None)
    assert port.drafts == [] and reply.ticket_draft is None
    assert reply.text.startswith("No problem")


def test_a_ticketing_outage_keeps_the_edited_draft_for_a_retry() -> None:
    port = _Recording(down=True)
    convo = _drafted(port=port)
    edits = TicketEdits(summary="Edited", description="Edited description")
    failed = convo.submit_ticket(edits)

    assert failed.ticket_draft is not None and failed.ticket_draft.summary == "Edited"
    port.down = False
    assert convo.submit_ticket(edits).text.startswith("Done")


def test_typing_yes_still_creates_the_drafted_ticket() -> None:
    port = _Recording()
    convo = _drafted(port=port)
    convo.send("yes")
    assert [d.summary for d in port.drafts] == ["Monitor flickering"]


def test_no_draft_no_form() -> None:
    with pytest.raises(NoDraftError):
        _conversation(_Drafter(), _Recording()).submit_ticket(None)


# -- the endpoint ---------------------------------------------------------------------------


def test_the_ticket_endpoint_creates_from_the_form_and_refuses_without_a_draft() -> None:
    port = _Recording()
    client = TestClient(create_app(lambda: _conversation(_Drafter(), port)))
    first = client.post("/chat", json={"message": f"I'm {_EMAIL}. {_ISSUE}"}).json()
    assert first["ticket_draft"]["priority"] == "Medium"
    assert first["draft_reasons"]["category"] == "hardware fault"

    session = first["session_id"]
    fields = {
        "summary": "Monitor flicker",
        "description": "Details",
        "category": "IT",
        "priority": "Low",
    }
    no_fields = client.post("/chat/ticket", json={"session_id": session, "action": "create"})
    assert no_fields.status_code == 422

    made = client.post(
        "/chat/ticket", json={"session_id": session, "action": "create", "fields": fields}
    )
    assert made.status_code == 200 and made.json()["reply"].startswith("Done")
    assert port.drafts[0].priority is Priority.LOW

    again = client.post(
        "/chat/ticket", json={"session_id": session, "action": "create", "fields": fields}
    )
    assert again.status_code == 409  # already created: no duplicate
    unknown = client.post("/chat/ticket", json={"session_id": "nope", "action": "cancel"})
    assert unknown.status_code == 404
