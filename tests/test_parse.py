"""Behavior of knowledge-base parsing at the parse_markdown / parse_kb seam."""

from pathlib import Path

import pytest

from smartdesk.ingestion.chunk import chunk_doc
from smartdesk.ingestion.parse import ParseError, parse_json, parse_kb, parse_markdown
from smartdesk.models import DocType, Domain

DOC = """\
---
doc_id: it-password-reset
title: Resetting Your Password
domain: IT
doc_type: procedure
---

## Reset a forgotten password

Go to the Self-Service Password Portal.
"""


def test_parse_markdown_extracts_front_matter_and_body() -> None:
    doc = parse_markdown(DOC, source="kb/it/password-reset.md")
    assert doc.doc_id == "it-password-reset"
    assert doc.title == "Resetting Your Password"
    assert doc.domain is Domain.IT
    assert doc.doc_type is DocType.PROCEDURE
    assert doc.source == "kb/it/password-reset.md"
    assert doc.body.startswith("## Reset a forgotten password")
    assert "front-matter" not in doc.body  # fence is stripped


def test_parse_markdown_rejects_missing_front_matter() -> None:
    with pytest.raises(ParseError):
        parse_markdown("# No front matter here\n", source="kb/x.md")


def test_parse_markdown_rejects_missing_required_key() -> None:
    text = "---\ntitle: No doc_id\ndomain: IT\ndoc_type: faq\n---\nbody\n"
    with pytest.raises(ParseError):
        parse_markdown(text, source="kb/x.md")


JSON_QA = """\
{
  "doc_id": "hr-policy-faq",
  "title": "NovaTech HR Policy FAQ",
  "domain": "HR",
  "doc_type": "faq",
  "qa": [
    {"question": "How often is the policy reviewed?", "answer": "Annually."},
    {"question": "Am I told about major changes?", "answer": "Yes, you are notified."}
  ]
}
"""


def test_parse_json_builds_a_faq_doc_one_section_per_pair() -> None:
    doc = parse_json(JSON_QA, source="hr/policy-faq.json")
    assert doc.doc_id == "hr-policy-faq"
    assert doc.domain is Domain.HR
    assert doc.doc_type is DocType.FAQ
    # Each Q&A becomes a chunk, cited by its question, with the answer as the body.
    chunks = chunk_doc(doc)
    assert [c.metadata.section for c in chunks] == [
        "How often is the policy reviewed?",
        "Am I told about major changes?",
    ]
    assert "Annually." in chunks[0].text
    assert all(c.metadata.doc_type is DocType.FAQ for c in chunks)


def test_parse_json_rejects_missing_key_and_bad_json() -> None:
    with pytest.raises(ParseError):
        parse_json('{"doc_id": "x", "title": "t", "domain": "HR"}', source="x.json")  # no qa
    with pytest.raises(ParseError):
        parse_json("{not valid json", source="x.json")


def test_parse_kb_walks_directory_and_derives_source(tmp_path: Path) -> None:
    (tmp_path / "it").mkdir()
    (tmp_path / "it" / "password-reset.md").write_text(DOC, encoding="utf-8")
    (tmp_path / "notes.txt").write_text("ignored, not markdown", encoding="utf-8")

    docs = parse_kb(tmp_path)

    assert len(docs) == 1
    assert docs[0].doc_id == "it-password-reset"
    # source is the POSIX-style path relative to the kb root, for stable citations.
    assert docs[0].source == "it/password-reset.md"


def test_parse_kb_dispatches_by_extension_and_skips_pdfs(tmp_path: Path) -> None:
    (tmp_path / "it").mkdir()
    (tmp_path / "hr").mkdir()
    (tmp_path / "it" / "password-reset.md").write_text(DOC, encoding="utf-8")
    (tmp_path / "hr" / "policy-faq.json").write_text(JSON_QA, encoding="utf-8")
    # A PDF is committed for format diversity but parsing is deferred to T4; it must not
    # break ingestion now.
    (tmp_path / "hr" / "handbook.pdf").write_bytes(b"%PDF-1.4 not parsed yet")

    docs = parse_kb(tmp_path)

    by_id = {d.doc_id: d for d in docs}
    assert set(by_id) == {"it-password-reset", "hr-policy-faq"}
    assert by_id["hr-policy-faq"].source == "hr/policy-faq.json"


def test_parse_kb_skips_markdown_without_front_matter(tmp_path: Path) -> None:
    # Documentation files (SOURCES.md, GAPS.md, README) live in kb/ but are not content.
    (tmp_path / "password-reset.md").write_text(DOC, encoding="utf-8")
    (tmp_path / "SOURCES.md").write_text("# Provenance\n\nFrom a dataset.\n", encoding="utf-8")

    docs = parse_kb(tmp_path)

    assert [d.doc_id for d in docs] == ["it-password-reset"]
