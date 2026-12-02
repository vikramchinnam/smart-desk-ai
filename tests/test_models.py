"""Behavior of the domain models at their construction/validation seam."""

import pytest
from pydantic import ValidationError

from smartdesk.models import (
    Category,
    ChunkMetadata,
    Citation,
    DocType,
    Domain,
    Employee,
    GoldQuestion,
    Priority,
    RetrievedChunk,
    Ticket,
    TicketDraft,
    TicketStatus,
)


def test_ticket_draft_accepts_valid_mandatory_fields() -> None:
    draft = TicketDraft(
        email="jane.doe@novatech.example",
        summary="VPN fails from home",
        description="Employee cannot connect to the VPN since Monday.",
    )
    assert draft.email == "jane.doe@novatech.example"
    assert draft.category is None  # optional, inferred later
    assert draft.priority is None


def test_ticket_draft_rejects_missing_mandatory_field() -> None:
    with pytest.raises(ValidationError):
        TicketDraft(email="jane.doe@novatech.example", summary="no description given")  # type: ignore[call-arg]


def test_ticket_draft_rejects_blank_summary() -> None:
    with pytest.raises(ValidationError):
        TicketDraft(
            email="jane.doe@novatech.example",
            summary="",
            description="has a description but empty summary",
        )


def test_ticket_draft_rejects_invalid_email() -> None:
    with pytest.raises(ValidationError):
        TicketDraft(
            email="not-an-email",
            summary="summary",
            description="description",
        )


def test_employee_validates_email() -> None:
    assert Employee(email="bob@novatech.example").email == "bob@novatech.example"
    with pytest.raises(ValidationError):
        Employee(email="nope")


def test_retrieved_chunk_carries_citable_metadata() -> None:
    meta = ChunkMetadata(
        doc_id="hr-leave-policy",
        title="Leave Policy",
        domain=Domain.HR,
        doc_type=DocType.POLICY,
        section="Casual Leave",
        source="kb/hr/leave-policy.md",
    )
    chunk = RetrievedChunk(text="12 casual leave days per year.", metadata=meta, score=0.81, rank=1)
    assert chunk.metadata.doc_id == "hr-leave-policy"
    assert chunk.rank == 1


def test_citation_and_ticket_and_gold_question_construct() -> None:
    Citation(doc_id="hr-leave-policy", title="Leave Policy", section="Casual Leave")
    Ticket(id="SD-1", url="https://x/SD-1", status=TicketStatus.OPEN, summary="VPN issue")
    GoldQuestion(
        id="q001",
        question="How many casual leave days do I get?",
        category="HR/Leave",
        answerable=True,
        relevant_doc_ids=["hr-leave-policy"],
        reference_answer="12 days per year.",
    )


def test_enums_expose_expected_values() -> None:
    assert {d.value for d in Domain} == {"IT", "HR", "Onboarding", "Payroll"}
    assert {d.value for d in DocType} == {"policy", "procedure", "table", "faq"}
    assert {p.value for p in Priority} == {"Low", "Medium", "High", "Critical"}
    assert {c.value for c in Category} == {"IT", "HR"}
    assert {s.value for s in TicketStatus} == {"Open", "In Progress", "Resolved", "Closed"}
