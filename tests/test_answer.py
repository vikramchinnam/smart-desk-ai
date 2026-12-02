"""Behavior of the grounding gate at the answer_question seam."""

import pytest

from smartdesk.agent.answer import AskResult, answer_question
from smartdesk.models import ChunkMetadata, DocType, Domain, RetrievedChunk


def _chunk(doc_id: str, section: str, score: float, rank: int) -> RetrievedChunk:
    return RetrievedChunk(
        text=f"text for {doc_id} / {section}",
        metadata=ChunkMetadata(
            doc_id=doc_id,
            title=doc_id.replace("-", " ").title(),
            domain=Domain.IT,
            doc_type=DocType.PROCEDURE,
            section=section,
            source=f"{doc_id}.md",
        ),
        score=score,
        rank=rank,
    )


class FakeRetriever:
    def __init__(self, chunks: list[RetrievedChunk]) -> None:
        self._chunks = chunks

    def retrieve(self, question: str, k: int = 5) -> list[RetrievedChunk]:
        return self._chunks[:k]


class SpyAnswerer:
    """Records the chunks it was asked to ground on; returns a fixed answer."""

    def __init__(self) -> None:
        self.seen: list[RetrievedChunk] | None = None

    def generate(self, question: str, chunks: list[RetrievedChunk]) -> str:
        self.seen = chunks
        return "You can reset it from the Self-Service Password Portal."


class ExplodingAnswerer:
    def generate(self, question: str, chunks: list[RetrievedChunk]) -> str:
        raise AssertionError("the answerer must not be called on a refusal")


class RefusingAnswerer:
    """Simulates the LLM self-assessing the context as insufficient."""

    def generate(self, question: str, chunks: list[RetrievedChunk]) -> str:
        return "I do not have enough information to answer that."


class CitingAnswerer:
    """Simulates the LLM citing specific context passages by their [number]."""

    def __init__(self, text: str) -> None:
        self._text = text

    def generate(self, question: str, chunks: list[RetrievedChunk]) -> str:
        return self._text


def test_grounded_question_is_answered_with_citations() -> None:
    retriever = FakeRetriever([_chunk("it-password-reset", "Reset", 0.6, 1)])
    answerer = SpyAnswerer()

    result = answer_question("how do I reset my password", retriever, answerer, min_score=0.3)

    assert isinstance(result, AskResult)
    assert result.answered is True
    assert "Self-Service Password Portal" in result.answer
    assert [(c.doc_id, c.section) for c in result.citations] == [("it-password-reset", "Reset")]


def test_question_with_no_retrieved_chunks_is_refused() -> None:
    result = answer_question("where do I park?", FakeRetriever([]), ExplodingAnswerer())

    assert result.answered is False
    assert "I do not have enough information" in result.answer
    assert result.citations == []


def test_question_below_threshold_is_refused_not_fabricated() -> None:
    weak = FakeRetriever([_chunk("payroll-payday", "When is payday?", 0.19, 1)])

    result = answer_question("where do I park my car?", weak, ExplodingAnswerer(), min_score=0.3)

    assert result.answered is False
    assert "I do not have enough information" in result.answer


def test_only_chunks_above_threshold_are_grounded_on_and_cited() -> None:
    retriever = FakeRetriever(
        [
            _chunk("it-password-reset", "Reset", 0.6, 1),
            _chunk("payroll-payday", "When is payday?", 0.1, 2),  # below threshold
        ]
    )
    answerer = SpyAnswerer()

    result = answer_question("reset my password", retriever, answerer, min_score=0.3)

    assert answerer.seen is not None
    assert [c.metadata.doc_id for c in answerer.seen] == ["it-password-reset"]
    assert [c.doc_id for c in result.citations] == ["it-password-reset"]


def test_citations_cover_only_the_passages_the_answer_used() -> None:
    # Three chunks clear the score gate, but the model's answer only cites [2]. Citations
    # must reflect what the answer drew on, not every retrieved chunk.
    retriever = FakeRetriever(
        [
            _chunk("it-vpn-setup", "Install", 0.5, 1),
            _chunk("it-password-reset", "Reset", 0.45, 2),
            _chunk("payroll-payday", "When is payday?", 0.4, 3),
        ]
    )
    answerer = CitingAnswerer("Reset it from the Self-Service Password Portal [2].")

    result = answer_question("reset my password", retriever, answerer, min_score=0.3)

    assert [c.doc_id for c in result.citations] == ["it-password-reset"]


def test_citations_fall_back_to_all_grounded_when_answer_cites_nothing() -> None:
    retriever = FakeRetriever(
        [
            _chunk("hr-leave-policy", "Casual leave", 0.6, 1),
            _chunk("hr-leave-policy", "Sick leave", 0.5, 2),
        ]
    )
    answerer = CitingAnswerer("You get 12 casual and 8 sick leave days.")  # no [n] markers

    result = answer_question("leave entitlements", retriever, answerer, min_score=0.3)

    assert [(c.doc_id, c.section) for c in result.citations] == [
        ("hr-leave-policy", "Casual leave"),
        ("hr-leave-policy", "Sick leave"),
    ]


def test_citations_are_deduplicated_by_document_and_section() -> None:
    retriever = FakeRetriever(
        [
            _chunk("hr-leave-policy", "Casual leave", 0.7, 1),
            _chunk("hr-leave-policy", "Casual leave", 0.5, 2),  # same doc+section
            _chunk("hr-leave-policy", "Sick leave", 0.4, 3),
        ]
    )

    result = answer_question("leave entitlements", retriever, SpyAnswerer(), min_score=0.3)

    assert [(c.doc_id, c.section) for c in result.citations] == [
        ("hr-leave-policy", "Casual leave"),
        ("hr-leave-policy", "Sick leave"),
    ]


def test_llm_self_assessment_of_insufficient_context_becomes_a_refusal() -> None:
    # The chunk clears the score threshold, but the model judges it insufficient. The
    # second gate (LLM self-assessment, spec §7.1) must turn that into a clean refusal
    # with no citations — not a "grounded" answer that merely reads like a refusal.
    retriever = FakeRetriever([_chunk("onboarding-day-one", "On your first day", 0.4, 1)])

    result = answer_question("where do I park?", retriever, RefusingAnswerer(), min_score=0.3)

    assert result.answered is False
    assert result.citations == []
    assert "I do not have enough information" in result.answer


def test_refusal_offers_a_ticket_so_the_flow_can_escalate() -> None:
    result = answer_question("anything", FakeRetriever([]), ExplodingAnswerer())
    assert "ticket" in result.answer.lower()


@pytest.mark.parametrize("bad_k", [0, -1])
def test_rejects_non_positive_k(bad_k: int) -> None:
    with pytest.raises(ValueError):
        answer_question("q", FakeRetriever([]), ExplodingAnswerer(), k=bad_k)
