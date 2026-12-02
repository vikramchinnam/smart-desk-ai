"""Behavior of section-aware chunking at the chunk_doc seam."""

from smartdesk.ingestion.chunk import chunk_doc
from smartdesk.ingestion.parse import ParsedDoc
from smartdesk.models import DocType, Domain


def _doc(body: str) -> ParsedDoc:
    return ParsedDoc(
        doc_id="it-password-reset",
        title="Resetting Your Password",
        domain=Domain.IT,
        doc_type=DocType.PROCEDURE,
        source="it/password-reset.md",
        body=body,
    )


def test_chunk_doc_splits_on_level_two_headings() -> None:
    doc = _doc("## Reset\n\nGo to the portal.\n\n## Locked out\n\nCall ext. 2020.")
    chunks = chunk_doc(doc)
    assert [c.metadata.section for c in chunks] == ["Reset", "Locked out"]
    assert chunks[0].text.startswith("## Reset")
    assert "Go to the portal." in chunks[0].text
    assert "Call ext. 2020." in chunks[1].text


def test_chunk_doc_carries_document_metadata_onto_each_chunk() -> None:
    chunks = chunk_doc(_doc("## A\n\nalpha\n\n## B\n\nbeta"))
    for chunk in chunks:
        assert chunk.metadata.doc_id == "it-password-reset"
        assert chunk.metadata.title == "Resetting Your Password"
        assert chunk.metadata.domain is Domain.IT
        assert chunk.metadata.source == "it/password-reset.md"


def test_chunk_doc_treats_headingless_body_as_one_section() -> None:
    chunks = chunk_doc(_doc("Just a flat paragraph with no headings."))
    assert len(chunks) == 1
    assert chunks[0].metadata.section is None
    assert "flat paragraph" in chunks[0].text


def test_chunk_doc_keeps_preamble_before_first_heading() -> None:
    chunks = chunk_doc(_doc("intro line\n\n## First\n\nbody"))
    assert chunks[0].metadata.section is None
    assert "intro line" in chunks[0].text
    assert chunks[1].metadata.section == "First"
