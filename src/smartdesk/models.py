"""Pydantic domain models for SmartDesk AI.

These mirror the vocabulary in GLOSSARY.md and are the single source of truth for the
shapes passed between the ingestion, retrieval, agent, and ticketing layers.
"""

from enum import StrEnum

from pydantic import BaseModel, EmailStr, Field


class Domain(StrEnum):
    """The knowledge-base domain a document belongs to."""

    IT = "IT"
    HR = "HR"
    ONBOARDING = "Onboarding"
    PAYROLL = "Payroll"


class DocType(StrEnum):
    """Shape of a source document, used to route chunking."""

    POLICY = "policy"
    PROCEDURE = "procedure"
    TABLE = "table"
    FAQ = "faq"


class Category(StrEnum):
    """Whether a support request is IT or HR."""

    IT = "IT"
    HR = "HR"


class Priority(StrEnum):
    """Support-ticket priority."""

    LOW = "Low"
    MEDIUM = "Medium"
    HIGH = "High"
    CRITICAL = "Critical"


class TicketStatus(StrEnum):
    """Lifecycle status of a support ticket on the external platform."""

    OPEN = "Open"
    IN_PROGRESS = "In Progress"
    RESOLVED = "Resolved"
    CLOSED = "Closed"


class ChunkMetadata(BaseModel):
    """Front-matter that rides on every indexed chunk; makes answers citable."""

    doc_id: str
    title: str
    domain: Domain
    doc_type: DocType
    section: str | None = None
    source: str


class Citation(BaseModel):
    """A reference to the source a grounded answer draws on."""

    doc_id: str
    title: str
    section: str | None = None


class RetrievedChunk(BaseModel):
    """A chunk returned by the retriever, with its score and rank.

    ``dense_rank`` / ``sparse_rank`` are set only by the hybrid retriever: where the chunk
    ranked under dense and under BM25 alone (None if absent from that ranking), so the live
    trace can show what BM25 changed.
    """

    text: str
    metadata: ChunkMetadata
    score: float
    rank: int
    dense_rank: int | None = None
    sparse_rank: int | None = None


class Employee(BaseModel):
    """A member of the organisation, identified by email (self-asserted; no auth)."""

    email: EmailStr


class TicketDraft(BaseModel):
    """A proposed support ticket, gathered before human-in-the-loop confirmation.

    email, summary, and description are mandatory; category is inferred and priority
    is optional. Construction fails if a mandatory field is missing or invalid.
    """

    email: EmailStr
    summary: str = Field(min_length=1)
    description: str = Field(min_length=1)
    category: Category | None = None
    priority: Priority | None = None


class Ticket(BaseModel):
    """A support ticket recorded on the external platform."""

    id: str
    status: TicketStatus
    summary: str
    url: str | None = None
    comments: list[str] = Field(default_factory=list)
    category: Category | None = None
    priority: Priority | None = None


class GoldQuestion(BaseModel):
    """One labelled entry in the evaluation gold set."""

    id: str
    question: str
    category: str
    answerable: bool
    relevant_doc_ids: list[str] = Field(default_factory=list)
    reference_answer: str | None = None
