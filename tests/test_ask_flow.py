"""End-to-end walking skeleton: ingest the seed KB, then ask and refuse.

This exercises the real pipeline, index, retriever, and grounding gate together over a
persistent Chroma index, using the deterministic HashingEmbedder and a fake answerer so
it runs offline. It is the executable form of ticket #20's acceptance criteria.
"""

from pathlib import Path

from smartdesk.agent.answer import answer_question
from smartdesk.ingestion.embed import HashingEmbedder
from smartdesk.ingestion.index import ChromaIndex
from smartdesk.ingestion.pipeline import ingest_kb
from smartdesk.models import RetrievedChunk
from smartdesk.retrieval.dense import DenseRetriever

KB_DIR = Path(__file__).resolve().parent.parent / "kb"
MIN_SCORE = 0.3


class StitchingAnswerer:
    """A no-LLM answerer: echoes the top chunk so the flow is deterministic offline."""

    def generate(self, question: str, chunks: list[RetrievedChunk]) -> str:
        return chunks[0].text


def _retriever(tmp_path: Path) -> DenseRetriever:
    embedder = HashingEmbedder()
    index = ChromaIndex.persistent(str(tmp_path / "chroma"))
    indexed = ingest_kb(KB_DIR, embedder=embedder, index=index)
    assert indexed > 0  # the seed KB produced chunks
    return DenseRetriever(embedder=embedder, index=index)


def test_password_reset_question_is_answered_with_citations(tmp_path: Path) -> None:
    retriever = _retriever(tmp_path)

    result = answer_question(
        "how do I reset my forgotten password?",
        retriever,
        StitchingAnswerer(),
        min_score=MIN_SCORE,
    )

    assert result.answered is True
    assert "it-password-reset" in {c.doc_id for c in result.citations}
    assert result.citations  # a grounded answer always carries at least one citation


def test_out_of_scope_question_is_refused_not_fabricated(tmp_path: Path) -> None:
    retriever = _retriever(tmp_path)

    result = answer_question(
        "where can I park my car at the office?",  # a deliberate gap in the KB
        retriever,
        StitchingAnswerer(),
        min_score=MIN_SCORE,
    )

    assert result.answered is False
    assert "I do not have enough information" in result.answer
    assert result.citations == []
