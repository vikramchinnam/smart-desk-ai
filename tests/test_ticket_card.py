"""The ticket card: a ticket's live status in a card, and comments added from it.

Offline: the conversation runs the real graph with a scripted classifier and the fake
ticketing system; the Jira adapter's reading of category and priority is tested on a
canned search response; the endpoints run through FastAPI's test client.
"""

from fastapi.testclient import TestClient

from smartdesk.agent.conversation import Conversation
from smartdesk.agent.intents import Intent
from smartdesk.agent.nodes import AgentDeps
from smartdesk.api.main import create_app
from smartdesk.models import Category, Priority, RetrievedChunk, TicketDraft, TicketStatus
from smartdesk.ticketing.email_map import EmailTicketMap
from smartdesk.ticketing.fake_adapter import FakeTicketing
from smartdesk.ticketing.jira_adapter import JiraAdapter

_ME = "arjun.mehta@novatech.example"
_OTHER = "priya.sharma@novatech.example"


class _Classifier:
    def classify(self, message: str, history: list[tuple[str, str]]) -> Intent:
        return Intent.STATUS


class _NoRetriever:
    def retrieve(self, question: str, k: int = 5) -> list[RetrievedChunk]:
        return []


class _NoAnswerer:
    def generate(self, question: str, chunks: list[RetrievedChunk]) -> str:
        raise AssertionError("not called")


def _port(*mine: str) -> FakeTicketing:
    port = FakeTicketing()
    for summary in mine:
        port.create_ticket(
            TicketDraft(
                email=_ME,
                summary=summary,
                description=summary,
                category=Category.IT,
                priority=Priority.HIGH,
            )
        )
    port.create_ticket(TicketDraft(email=_OTHER, summary="Payslip", description="Payslip"))
    return port


def _conversation(port: FakeTicketing) -> Conversation:
    deps = AgentDeps(
        retriever=_NoRetriever(),
        answerer=_NoAnswerer(),
        port=port,
        email_map=EmailTicketMap(":memory:"),
        classifier=_Classifier(),
    )
    return Conversation(deps)


def test_one_ticket_comes_back_as_a_card_with_category_and_priority() -> None:
    reply = _conversation(_port("Monitor flickering")).send(f"status for {_ME}")

    assert reply.ticket_view is not None and reply.ticket_choices == []
    assert (reply.ticket_view.id, reply.ticket_view.status) == ("SD-1", TicketStatus.OPEN)
    assert (reply.ticket_view.category, reply.ticket_view.priority) == (
        Category.IT,
        Priority.HIGH,
    )
    assert "Category: IT · Priority: High" in reply.text  # the chat/CLI text shows them too


def test_several_tickets_come_back_as_a_list_and_open_shows_one() -> None:
    convo = _conversation(_port("Monitor flickering", "Printer"))
    listed = convo.send(f"status for {_ME}")
    assert [t.id for t in listed.ticket_choices] == ["SD-2", "SD-1"]
    assert listed.ticket_view is None

    opened = convo.view_ticket("sd-1")  # any case
    assert opened.ticket_view is not None and opened.ticket_view.summary == "Monitor flickering"
    assert [(e.component, e.action) for e in opened.trace] == [
        ("router", "route"),
        ("ticketing", "list"),
    ]


def test_a_comment_from_the_card_is_posted_and_shown_on_the_card() -> None:
    port = _port("Monitor flickering")
    convo = _conversation(port)
    convo.send(f"status for {_ME}")
    reply = convo.comment_on_ticket("SD-1", "It also happens on my second monitor.")

    assert reply.text.startswith("Sent — I've added your comment to SD-1")
    assert reply.ticket_view is not None
    assert reply.ticket_view.comments[-1] == (
        f"Reply from {_ME}: It also happens on my second monitor."
    )
    assert port.created["SD-1"][0].comments == reply.ticket_view.comments  # really posted
    assert ("ticketing", "comment") in [(e.component, e.action) for e in reply.trace]


def test_someone_elses_ticket_can_be_neither_opened_nor_commented_on() -> None:
    port = _port("Monitor flickering")
    convo = _conversation(port)
    convo.send(f"status for {_ME}")
    theirs = "SD-2"  # Priya's

    for reply in (convo.view_ticket(theirs), convo.comment_on_ticket(theirs, "hello")):
        assert reply.ticket_view is None
        assert reply.text == f"I couldn't find ticket {theirs} among your tickets."
    assert port.created[theirs][0].comments == []  # nothing written


def test_without_an_email_the_card_actions_ask_for_it() -> None:
    reply = _conversation(_port("Monitor flickering")).view_ticket("SD-1")
    assert reply.ticket_view is None and "email" in reply.text


def test_the_jira_adapter_reads_category_and_priority() -> None:
    issue = {
        "key": "SD-14",
        "fields": {
            "summary": "Monitor flickering",
            "status": {"name": "In Progress"},
            "labels": ["IT", f"reporter:{_ME}"],
            "priority": {"name": "Highest"},
            "comment": {"comments": []},
        },
    }

    def post(url: str, body: dict, auth: tuple[str, str]) -> dict:
        assert "priority" in body["fields"]  # the search asks for it
        return {"issues": [issue]}

    jira = JiraAdapter("https://x.example", "bot", "token", "SD", post=post)
    [ticket] = jira.list_tickets_for(_ME)
    assert (ticket.category, ticket.priority) == (Category.IT, Priority.CRITICAL)
    assert ticket.status is TicketStatus.IN_PROGRESS


def test_the_view_and_comment_endpoints() -> None:
    port = _port("Monitor flickering", "Printer")
    client = TestClient(create_app(lambda: _conversation(port)))
    listed = client.post("/chat", json={"message": f"status for {_ME}"}).json()
    assert [t["id"] for t in listed["ticket_choices"]] == ["SD-2", "SD-1"]
    session = listed["session_id"]

    opened = client.post("/chat/ticket/view", json={"session_id": session, "ticket_id": "SD-1"})
    assert opened.json()["ticket_view"]["priority"] == "High"

    commented = client.post(
        "/chat/ticket/comment",
        json={"session_id": session, "ticket_id": "SD-1", "text": "Still flickering"},
    ).json()
    assert commented["ticket_view"]["comments"][-1].endswith("Still flickering")

    blank = client.post(
        "/chat/ticket/comment", json={"session_id": session, "ticket_id": "SD-1", "text": " "}
    )
    assert blank.status_code == 422
    unknown = client.post("/chat/ticket/view", json={"session_id": "nope", "ticket_id": "SD-1"})
    assert unknown.status_code == 404
