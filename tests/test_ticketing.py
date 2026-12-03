"""Behavior of the ticketing adapters, the email map, and the HITL escalation flow."""

import pytest
from pydantic import ValidationError

from smartdesk.agent.escalate import confirm_and_create, render_draft
from smartdesk.models import Category, Priority, TicketDraft, TicketStatus
from smartdesk.ticketing.email_map import EmailTicketMap
from smartdesk.ticketing.fake_adapter import FakeTicketing
from smartdesk.ticketing.jira_adapter import JiraAdapter, issue_payload


def _draft(**overrides: object) -> TicketDraft:
    fields: dict = {
        "email": "dana@novatech.example",
        "summary": "Laptop won't boot",
        "description": "Black screen after the latest update; power light is on.",
    }
    fields.update(overrides)
    return TicketDraft(**fields)  # type: ignore[arg-type]


# --- TicketDraft: mandatory-field guarantee (rubric B) ---------------------------------


@pytest.mark.parametrize("missing", ["email", "summary", "description"])
def test_ticket_draft_requires_every_mandatory_field(missing: str) -> None:
    fields = {
        "email": "dana@novatech.example",
        "summary": "x",
        "description": "y",
    }
    del fields[missing]
    with pytest.raises(ValidationError):
        TicketDraft(**fields)  # type: ignore[arg-type]


@pytest.mark.parametrize("blank", ["summary", "description"])
def test_ticket_draft_rejects_empty_mandatory_text(blank: str) -> None:
    with pytest.raises(ValidationError):
        _draft(**{blank: ""})


def test_ticket_draft_rejects_invalid_email() -> None:
    with pytest.raises(ValidationError):
        _draft(email="not-an-email")


# --- Fake adapter ----------------------------------------------------------------------


def test_fake_adapter_mints_sequential_ids_and_returns_a_link() -> None:
    port = FakeTicketing(project_key="SD")

    first = port.create_ticket(_draft())
    second = port.create_ticket(_draft(summary="VPN down"))

    assert (first.id, second.id) == ("SD-1", "SD-2")
    assert first.status is TicketStatus.OPEN
    assert first.url and first.id in first.url


def test_fake_adapter_stamps_the_reporter_email() -> None:
    port = FakeTicketing()
    ticket = port.create_ticket(_draft(email="erin@novatech.example"))
    _, reporter = port.created[ticket.id]
    assert reporter == "erin@novatech.example"


# --- Jira adapter: payload shape + create via injected transport -----------------------


def test_issue_payload_carries_mandatory_fields_as_adf() -> None:
    payload = issue_payload("SD", _draft())["fields"]

    assert payload["project"] == {"key": "SD"}
    assert payload["summary"] == "Laptop won't boot"
    assert payload["description"]["type"] == "doc"
    text = payload["description"]["content"][0]["content"][0]["text"]
    assert text.startswith("Black screen")
    assert "labels" not in payload  # category omitted → no label


def test_issue_payload_maps_category_and_priority_when_present() -> None:
    payload = issue_payload("SD", _draft(category=Category.IT, priority=Priority.HIGH))["fields"]
    assert payload["labels"] == ["IT"]
    assert payload["priority"] == {"name": "High"}


def test_jira_adapter_creates_an_issue_and_builds_the_ticket() -> None:
    sent: dict = {}

    def fake_post(url: str, body: dict, auth: tuple[str, str]) -> dict:
        sent["url"] = url
        sent["body"] = body
        sent["auth"] = auth
        return {"id": "10001", "key": "SD-42"}

    adapter = JiraAdapter(
        "https://novatech.atlassian.net/",
        "admin@novatech.example",
        "token-123",
        "SD",
        post=fake_post,
    )
    ticket = adapter.create_ticket(_draft())

    assert sent["url"] == "https://novatech.atlassian.net/rest/api/3/issue"
    assert sent["auth"] == ("admin@novatech.example", "token-123")
    assert ticket.id == "SD-42"
    assert ticket.url == "https://novatech.atlassian.net/browse/SD-42"
    assert ticket.status is TicketStatus.OPEN


# --- Email map: persistence + per-email isolation --------------------------------------


def test_email_map_records_and_returns_tickets_for_an_email() -> None:
    port = FakeTicketing()
    email_map = EmailTicketMap(":memory:")
    ticket = port.create_ticket(_draft(email="dana@novatech.example"))

    email_map.record("dana@novatech.example", ticket)

    found = email_map.tickets_for("dana@novatech.example")
    assert [t.id for t in found] == [ticket.id]


def test_email_map_isolates_by_reporter_email() -> None:
    port = FakeTicketing()
    email_map = EmailTicketMap(":memory:")
    email_map.record("dana@novatech.example", port.create_ticket(_draft()))

    # A different email must not see Dana's ticket, and gets no hint it exists.
    assert email_map.tickets_for("mallory@novatech.example") == []


def test_email_map_record_is_idempotent() -> None:
    port = FakeTicketing()
    email_map = EmailTicketMap(":memory:")
    ticket = port.create_ticket(_draft())
    email_map.record("dana@novatech.example", ticket)
    email_map.record("dana@novatech.example", ticket)  # same ticket again
    assert len(email_map.tickets_for("dana@novatech.example")) == 1


def test_email_map_persists_across_connections(tmp_path: object) -> None:
    db = str(tmp_path / "tickets.db")  # type: ignore[operator]
    port = FakeTicketing()
    ticket = port.create_ticket(_draft())
    EmailTicketMap(db).record("dana@novatech.example", ticket)

    reopened = EmailTicketMap(db)
    assert [t.id for t in reopened.tickets_for("dana@novatech.example")] == [ticket.id]


# --- HITL escalation flow --------------------------------------------------------------


def test_confirm_and_create_creates_only_after_confirmation() -> None:
    port = FakeTicketing()
    email_map = EmailTicketMap(":memory:")

    ticket = confirm_and_create(_draft(), port, email_map, confirm=lambda _text: True)

    assert ticket is not None
    assert ticket.id == "SD-1"
    assert [t.id for t in email_map.tickets_for("dana@novatech.example")] == ["SD-1"]


def test_declining_confirmation_creates_nothing() -> None:
    port = FakeTicketing()
    email_map = EmailTicketMap(":memory:")

    ticket = confirm_and_create(_draft(), port, email_map, confirm=lambda _text: False)

    assert ticket is None
    assert port.created == {}  # the port was never called
    assert email_map.tickets_for("dana@novatech.example") == []


def test_confirm_is_shown_the_draft_details() -> None:
    seen: list[str] = []

    def spy_confirm(text: str) -> bool:
        seen.append(text)
        return False

    confirm_and_create(
        _draft(category=Category.IT, priority=Priority.HIGH),
        FakeTicketing(),
        EmailTicketMap(":memory:"),
        confirm=spy_confirm,
    )

    assert len(seen) == 1
    assert "dana@novatech.example" in seen[0]
    assert "Laptop won't boot" in seen[0]


def test_render_draft_shows_optional_fields_only_when_set() -> None:
    assert "Priority" not in render_draft(_draft())
    assert "Priority:    High" in render_draft(_draft(priority=Priority.HIGH))
