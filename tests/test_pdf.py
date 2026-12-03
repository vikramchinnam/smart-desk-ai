"""Behavior of PDF parsing at the parse_pdf / parse_kb seam.

PDFs carry no front-matter, so their metadata is derived from the file's location in the
knowledge base (the domain folder) and its first line of text (the title). Test PDFs are
generated on the fly with fpdf2 so the tests stay self-contained.
"""

from pathlib import Path

import pytest
from fpdf import FPDF
from fpdf.enums import XPos, YPos

from smartdesk.ingestion.parse import ParseError, parse_kb, parse_pdf
from smartdesk.models import DocType, Domain


def _make_pdf(path: Path, lines: list[str]) -> None:
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    for line in lines:
        pdf.multi_cell(0, 7, line, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))


def test_parse_pdf_extracts_text_and_derives_metadata_from_path(tmp_path: Path) -> None:
    pdf = tmp_path / "hr" / "code-of-conduct.pdf"
    _make_pdf(pdf, ["NovaTech Code of Conduct", "We act with integrity and respect."])

    doc = parse_pdf(pdf, source="hr/code-of-conduct.pdf")

    assert doc.domain is Domain.HR  # from the folder
    assert doc.doc_type is DocType.POLICY  # PDFs default to policy
    assert doc.doc_id == "hr-code-of-conduct"  # folder + filename stem
    assert "Code of Conduct" in doc.title  # from the first line of text
    assert "integrity" in doc.body


def test_parse_pdf_rejects_a_pdf_outside_a_domain_folder(tmp_path: Path) -> None:
    pdf = tmp_path / "loose.pdf"
    _make_pdf(pdf, ["No domain", "body"])
    with pytest.raises(ParseError):
        parse_pdf(pdf, source="loose.pdf")


def test_parse_kb_now_ingests_pdfs(tmp_path: Path) -> None:
    _make_pdf(tmp_path / "it" / "security.pdf", ["Data Security Policy", "Classify data."])

    docs = parse_kb(tmp_path)

    pdf_docs = [d for d in docs if d.source.endswith(".pdf")]
    assert len(pdf_docs) == 1
    assert pdf_docs[0].domain is Domain.IT
    assert pdf_docs[0].doc_type is DocType.POLICY
