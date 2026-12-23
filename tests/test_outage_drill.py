"""Outage drills: a chosen backend looks unreachable for one turn, to demo degradation.

The drill lives in the resilience wrappers, so everything above them runs its real handling.
Also covers the shared answer cache's clear endpoint, the other demo tool.
"""

import json

import pytest
from fastapi.testclient import TestClient

from smartdesk.agent.conversation import Conversation, Reply
from smartdesk.agent.intents import Intent
from smartdesk.agent.nodes import AgentDeps
from smartdesk.api.main import create_app
from smartdesk.models import RetrievedChunk, Ticket, TicketDraft
from smartdesk.resilience import (
    ServiceError,
    SimulatedOutageError,
    call_jira,
    call_openai,
    simulated_outage,
)
from smartdesk.ticketing.email_map import EmailTicketMap
from smartdesk.ticketing.fake_adapter import FakeTicketing


def _never() -> str:
    raise AssertionError("the backend must not be called during its drill")


def test_a_jira_drill_fails_jira_calls_politely_without_calling_jira() -> None:
    with simulated_outage("ticketing"), pytest.raises(ServiceError) as caught:
        call_jira(_never)
    assert caught.value.service == "ticketing"
    assert "ticketing system" in caught.value.user_message
    assert isinstance(caught.value.__cause__, SimulatedOutageError)


def test_a_drill_takes_down_only_its_own_part() -> None:
    with simulated_outage("answer"):
        assert call_openai(lambda: "routed", part="classifier") == "routed"
        assert call_openai(lambda: "drafted", part="drafter") == "drafted"
        assert call_jira(lambda: "SD-1") == "SD-1"
        with pytest.raises(ServiceError):
            call_openai(_never, part="answer")
    with simulated_outage("assistant"):
        for part in ("classifier", "answer", "drafter", "assistant"):
            with pytest.raises(ServiceError):
                call_openai(_never, part=part)


def test_nothing_is_simulated_outside_the_drill_or_when_it_is_off() -> None:
    with simulated_outage("ticketing"):
        pass
    assert call_jira(lambda: "ok") == "ok"
    with simulated_outage(None):
        assert call_openai(lambda: "ok", part="answer") == "ok"


class _JiraBackedFake:
    """A conversation whose every action reads Jira, degrading like the real one does."""

    email = None

    def _turn(self) -> Reply:
        try:
            return Reply(text=call_jira(lambda: "Here are your tickets."), route="status")
        except ServiceError as exc:
            return Reply(text=exc.user_message, route="status")

    def send(self, message: str, **_: object) -> Reply:
        return self._turn()

    def view_ticket(self, ticket_id: str, **_: object) -> Reply:
        return self._turn()


def test_the_api_applies_a_drill_to_that_turn_only() -> None:
    client = TestClient(create_app(_JiraBackedFake))  # type: ignore[arg-type]
    down = client.post("/chat", json={"message": "status", "simulate_outage": "ticketing"})
    sid = down.json()["session_id"]
    up = client.post("/chat", json={"message": "status", "session_id": sid})

    assert "trouble reaching the ticketing system" in down.json()["reply"]
    assert up.json()["reply"] == "Here are your tickets."
    view = client.post(
        "/chat/ticket/view",
        json={"session_id": sid, "ticket_id": "SD-1", "simulate_outage": "ticketing"},
    )
    assert "trouble reaching the ticketing system" in view.json()["reply"]


def test_a_drill_reaches_the_streamed_turn_which_runs_on_its_own_thread() -> None:
    client = TestClient(create_app(_JiraBackedFake))  # type: ignore[arg-type]
    body = client.post(
        "/chat/stream", json={"message": "status", "simulate_outage": "ticketing"}
    ).text
    final = json.loads(body.strip().splitlines()[-1])
    assert final["type"] == "reply"
    assert "trouble reaching the ticketing system" in final["reply"]


def test_an_unknown_drill_is_refused() -> None:
    client = TestClient(create_app(_JiraBackedFake))  # type: ignore[arg-type]
    resp = client.post("/chat", json={"message": "hi", "simulate_outage": "database"})
    assert resp.status_code == 422


def test_clear_cache_empties_the_shared_cache_and_says_how_many() -> None:
    held = [4]

    def clear() -> int:
        cleared, held[0] = held[0], 0
        return cleared

    client = TestClient(create_app(_JiraBackedFake, clear_cache=clear))  # type: ignore[arg-type]
    assert client.post("/cache/clear").json() == {"cleared": 4}
    assert client.post("/cache/clear").json() == {"cleared": 0}
    no_cache = TestClient(create_app(_JiraBackedFake))  # type: ignore[arg-type]
    assert no_cache.post("/cache/clear").json() == {"cleared": 0}


# -- the conversation after an outage --------------------------------------------------------

_ME = "arjun.mehta@novatech.example"


class _ByMessage:
    """A classifier scripted per message."""

    def __init__(self, intents: dict[str, Intent]) -> None:
        self._intents = intents

    def classify(self, message: str, history: list[tuple[str, str]]) -> Intent:
        return self._intents[message]


class _NoRetriever:
    def retrieve(self, question: str, k: int = 5) -> list[RetrievedChunk]:
        return []


class _NoAnswerer:
    def generate(self, question: str, chunks: list[RetrievedChunk]) -> str:
        raise AssertionError("not called")


class _JiraDownOnce(FakeTicketing):
    """Ticketing that is unreachable for the first lookup, then recovers."""

    def __init__(self) -> None:
        super().__init__()
        self.down = True

    def list_tickets_for(self, email: str) -> list[Ticket]:
        with simulated_outage("ticketing" if self.down else None):
            return call_jira(lambda: super(_JiraDownOnce, self).list_tickets_for(email))


def _conversation(port: FakeTicketing) -> Conversation:
    classifier = _ByMessage(
        {"What's the status of my tickets?": Intent.STATUS, "hello": Intent.SMALLTALK}
    )
    deps = AgentDeps(
        retriever=_NoRetriever(),
        answerer=_NoAnswerer(),
        port=port,
        email_map=EmailTicketMap(":memory:"),
        classifier=classifier,
    )
    return Conversation(deps)


def test_after_a_failed_status_check_the_email_is_kept_and_a_retry_works() -> None:
    port = _JiraDownOnce()
    port.create_ticket(TicketDraft(email=_ME, summary="Monitor flickering", description="x"))
    convo = _conversation(port)
    convo.send("What's the status of my tickets?")
    failed = convo.send(_ME)

    assert "trouble reaching the ticketing system" in failed.text
    assert convo.email == _ME  # not asked for again
    port.down = False
    retried = convo.send("What's the status of my tickets?")
    assert retried.ticket_view is not None and retried.ticket_view.summary == "Monitor flickering"


def test_a_reply_without_the_email_asked_for_starts_a_fresh_turn() -> None:
    convo = _conversation(FakeTicketing())
    asked = convo.send("What's the status of my tickets?")
    assert "email address" in asked.text

    moved_on = convo.send("hello")  # not an email: answered as itself, not re-asked
    assert "email address" not in moved_on.text
