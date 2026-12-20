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


class _ModedRetriever:
    """A retriever that names its mode and returns chunks with dense/BM25 provenance."""

    def __init__(self, mode: str, chunks: list[RetrievedChunk]) -> None:
        self.mode = mode
        self._chunks = chunks

    def retrieve(self, question: str, k: int = 5) -> list[RetrievedChunk]:
        return self._chunks


def _hit(doc_id: str, rank: int, dense_rank: int | None, score: float = 0.5) -> RetrievedChunk:
    meta = ChunkMetadata(
        doc_id=doc_id,
        title=doc_id,
        domain=Domain.IT,
        doc_type=DocType.PROCEDURE,
        section="s",
        source=f"{doc_id}.md",
    )
    return RetrievedChunk(
        text=doc_id, metadata=meta, score=score, rank=rank, dense_rank=dense_rank, sparse_rank=1
    )


def _search_detail(retriever: _ModedRetriever) -> str:
    deps = AgentDeps(
        retriever=retriever,
        answerer=_Answerer(),
        port=FakeTicketing(),
        email_map=EmailTicketMap(":memory:"),
        classifier=_Classifier(Intent.ANSWER),
    )
    reply = Conversation(deps, TraceRecorder(clock=lambda: _NOON)).send("q?")
    (search,) = [e for e in reply.trace if e.component == "knowledge_base"]
    return search.detail


def test_a_hybrid_search_records_what_bm25_moved_up_and_down() -> None:
    hits = [
        _hit("it-vpn-setup", rank=1, dense_rank=3, score=0.42),  # BM25 raised it 3 -> 1
        _hit("it-support-faq", rank=2, dense_rank=2, score=0.56),  # unchanged
        _hit("it-password-reset", rank=3, dense_rank=1, score=0.35),  # BM25 lowered it 1 -> 3
    ]
    detail = _search_detail(_ModedRetriever("hybrid", hits))
    assert detail == (
        "hits=3  top=0.56  mode=hybrid  bm25_up=1  bm25_down=1"
        "  lift=it-vpn-setup:3>1  drop=it-password-reset:1>3"
    )


def test_a_hybrid_search_that_keeps_the_dense_order_says_so() -> None:
    hits = [_hit("a", rank=1, dense_rank=1), _hit("b", rank=2, dense_rank=2)]
    detail = _search_detail(_ModedRetriever("hybrid", hits))
    assert detail == "hits=2  top=0.50  mode=hybrid  bm25_up=0  bm25_down=0"


def test_a_dense_only_search_is_labelled_dense() -> None:
    detail = _search_detail(_ModedRetriever("dense", [_hit("a", rank=1, dense_rank=None)]))
    assert detail == "hits=1  top=0.50  mode=dense"


def test_send_hands_each_event_to_a_listener_as_it_is_recorded() -> None:
    convo = _conversation(Intent.ANSWER, Intent.SMALLTALK)
    live: list[tuple[str, str]] = []

    reply = convo.send(
        "how do I set up the VPN?", on_event=lambda e: live.append((e.component, e.action))
    )

    # The listener saw every step, in order, before send returned the full trace.
    assert live == [(e.component, e.action) for e in reply.trace]
    convo.send("hello again")  # a later turn without a listener doesn't call the old one
    assert len(live) == len(reply.trace)


def test_a_bm25_only_search_is_labelled_bm25() -> None:
    detail = _search_detail(_ModedRetriever("bm25", [_hit("a", rank=1, dense_rank=4)]))
    assert detail == "hits=1  top=0.50  mode=bm25"


def test_a_compare_search_records_both_top_lists() -> None:
    retriever = _ModedRetriever("compare", [_hit("b", rank=1, dense_rank=2), _hit("a", 2, 1)])
    retriever.compared = [_hit("a", 1, 1), _hit("b", 2, 2)]  # type: ignore[attr-defined]
    detail = _search_detail(retriever)
    assert detail == (
        "hits=2  top=0.50  mode=compare  bm25_up=1  bm25_down=1  lift=b:2>1  drop=a:1>2"
        "  dense_top=a,b  hybrid_top=b,a"
    )


class _SwitchRecorder(_Retriever):
    def __init__(self) -> None:
        self.modes: list[str] = []

    def use(self, mode: str) -> None:
        self.modes.append(mode)


def test_send_with_a_search_mode_switches_the_retriever_before_the_turn() -> None:
    retriever = _SwitchRecorder()
    deps = AgentDeps(
        retriever=retriever,
        answerer=_Answerer(),
        port=FakeTicketing(),
        email_map=EmailTicketMap(":memory:"),
        classifier=_Classifier(Intent.ANSWER, Intent.ANSWER),
    )
    convo = Conversation(deps)
    convo.send("q?", search_mode="bm25")
    convo.send("q?")  # no mode: keep the current one
    assert retriever.modes == ["bm25"]


def test_send_with_a_search_mode_on_a_fixed_retriever_is_refused() -> None:
    import pytest

    with pytest.raises(ValueError, match="fixed search mode"):
        _conversation(Intent.ANSWER).send("q?", search_mode="dense")
