"""Behavior of the per-turn trace returned on Conversation.send (smartdesk.agent.trace).

The trace is what the Streamlit UI shows as its live trace and audit log, so these tests
pin down what a turn records: the route, then each backend call in order, scoped to the
turn, with ids and the session email but no message text, and failures marked.
"""

from datetime import datetime

from smartdesk.agent.conversation import Conversation
from smartdesk.agent.intents import Intent
from smartdesk.agent.nodes import AgentDeps
from smartdesk.agent.trace import TraceEvent, TraceRecorder
from smartdesk.models import ChunkMetadata, DocType, Domain, RetrievedChunk, Ticket, TicketDraft
from smartdesk.resilience import ServiceError
from smartdesk.ticketing.email_map import EmailTicketMap
from smartdesk.ticketing.fake_adapter import FakeTicketing

_NOON = datetime(2026, 12, 19, 12, 0, 0)


class _Classifier:
    def __init__(self, *intents: Intent) -> None:
        self._intents = list(intents)

    def classify(self, message: str, history: list[tuple[str, str]]) -> Intent:
        return self._intents.pop(0)


class _Retriever:
    def retrieve(self, question: str, k: int = 5) -> list[RetrievedChunk]:
        meta = ChunkMetadata(
            doc_id="it-vpn",
            title="VPN Setup",
            domain=Domain.IT,
            doc_type=DocType.PROCEDURE,
            section="Install",
            source="kb/it/vpn.md",
        )
        return [RetrievedChunk(text="Install the VPN client.", metadata=meta, score=0.9, rank=1)]


class _Answerer:
    def generate(self, question: str, chunks: list[RetrievedChunk]) -> str:
        return "Install the VPN client from the portal [1]."


class _DownTicketing(FakeTicketing):
    def create_ticket(self, draft: TicketDraft) -> Ticket:
        raise ServiceError("The ticketing system is unavailable.", service="ticketing")


def _conversation(*intents: Intent, port: FakeTicketing | None = None) -> Conversation:
    deps = AgentDeps(
        retriever=_Retriever(),
        answerer=_Answerer(),
        port=port or FakeTicketing(),
        email_map=EmailTicketMap(":memory:"),
        classifier=_Classifier(*intents),
    )
    return Conversation(deps, TraceRecorder(clock=lambda: _NOON))


def _steps(trace: list[TraceEvent]) -> list[tuple[str, str, str]]:
    return [(e.component, e.action, e.detail) for e in trace]


def test_answer_turn_records_classification_route_search_and_generation_in_order() -> None:
    reply = _conversation(Intent.ANSWER).send("how do I set up the VPN?")

    assert reply.route == "answer"
    assert _steps(reply.trace) == [
        ("assistant_model", "classify", "intent=answer"),
        ("router", "route", "answer"),
        ("knowledge_base", "search", "hits=1  top=0.90"),
        ("assistant_model", "generate", "passages=1"),
    ]
    assert all(e.ok and e.at == _NOON for e in reply.trace)


def test_confirmation_turn_records_the_ticket_created_on_behalf_of_the_session_email() -> None:
    convo = _conversation(Intent.ESCALATE)
    draft_turn = convo.send("raise a ticket, my monitor flickers. I'm lee@novatech.example")
    assert draft_turn.route == "escalate"
    assert not any(e.component == "ticketing" for e in draft_turn.trace)  # drafted only

    done = convo.send("yes")

    assert done.route == "confirm"
    # A pending follow-up is routed without asking the model, and the trace starts fresh.
    assert _steps(done.trace) == [
        ("router", "route", "confirm"),
        ("ticketing", "create", "SD-1  on_behalf=lee@novatech.example"),
    ]


def test_trace_never_carries_the_message_text() -> None:
    reply = _conversation(Intent.ANSWER).send("how do I set up the VPN?")
    assert not any("VPN" in e.detail for e in reply.trace)


def test_a_backend_outage_is_recorded_as_a_failed_step() -> None:
    convo = _conversation(Intent.ESCALATE, port=_DownTicketing())
    convo.send("open a ticket, my badge is broken. I'm sam@novatech.example")

    reply = convo.send("yes")

    assert "unavailable" in reply.text  # still the polite degraded reply
    assert reply.route == "confirm"
    failed = reply.trace[-1]
    assert (failed.component, failed.action, failed.ok) == ("ticketing", "create", False)
    assert failed.detail == "unavailable  on_behalf=sam@novatech.example"
