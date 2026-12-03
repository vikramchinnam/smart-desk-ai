"""Acceptance checks for the committed NovaTech knowledge base (ticket T3).

These assert properties of the real ``kb/`` directory, so they fail if the knowledge base
regresses below the ticket's bar: coverage, format diversity, documented gaps, and a clean
ingest.
"""

from pathlib import Path

from smartdesk.ingestion.chunk import chunk_doc
from smartdesk.ingestion.parse import parse_kb
from smartdesk.models import DocType, Domain

KB_DIR = Path(__file__).resolve().parent.parent / "kb"


def _docs():
    return parse_kb(KB_DIR)


def test_whole_kb_ingests_cleanly() -> None:
    # parse_kb raising on any file would mean the KB does not ingest cleanly.
    docs = _docs()
    assert docs, "no documents parsed from kb/"
    for doc in docs:
        assert chunk_doc(doc), f"{doc.source} produced no chunks"


def test_at_least_thirty_entries_across_all_four_domains() -> None:
    docs = _docs()
    chunks = [c for d in docs for c in chunk_doc(d)]
    assert len(chunks) >= 30
    domains = {c.metadata.domain for c in chunks}
    assert domains == {Domain.IT, Domain.HR, Domain.ONBOARDING, Domain.PAYROLL}


def test_every_doc_type_is_represented() -> None:
    doc_types = {d.doc_type for d in _docs()}
    assert doc_types == {DocType.POLICY, DocType.PROCEDURE, DocType.TABLE, DocType.FAQ}


def test_mixed_source_formats_are_present() -> None:
    suffixes = {p.suffix.lower() for p in KB_DIR.rglob("*") if p.is_file()}
    assert {".md", ".json", ".pdf"} <= suffixes


def test_pdfs_are_parsed_and_chunked() -> None:
    # As of T4, committed PDFs are parsed (domain from folder, doc_type policy) and chunked.
    pdfs = list(KB_DIR.rglob("*.pdf"))
    assert len(pdfs) >= 2
    pdf_docs = [d for d in _docs() if d.source.endswith(".pdf")]
    assert len(pdf_docs) == len(pdfs)
    for doc in pdf_docs:
        assert doc.doc_type is DocType.POLICY
        assert chunk_doc(doc), f"{doc.source} produced no chunks"


def test_deliberate_gaps_are_documented() -> None:
    gaps = (KB_DIR / "GAPS.md").read_text(encoding="utf-8")
    # Each documented gap is a table row "| n | topic | question |".
    gap_rows = [ln for ln in gaps.splitlines() if ln.strip().startswith("| ") and "|" in ln]
    data_rows = [ln for ln in gap_rows if ln.split("|")[1].strip().isdigit()]
    assert len(data_rows) >= 5
