"""Behavior of knowledge-base parsing at the parse_markdown / parse_kb seam."""

from pathlib import Path

import pytest

from smartdesk.ingestion.parse import ParseError, parse_kb, parse_markdown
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


def test_parse_kb_walks_directory_and_derives_source(tmp_path: Path) -> None:
    (tmp_path / "it").mkdir()
    (tmp_path / "it" / "password-reset.md").write_text(DOC, encoding="utf-8")
    (tmp_path / "notes.txt").write_text("ignored, not markdown", encoding="utf-8")

    docs = parse_kb(tmp_path)

    assert len(docs) == 1
    assert docs[0].doc_id == "it-password-reset"
    # source is the POSIX-style path relative to the kb root, for stable citations.
    assert docs[0].source == "it/password-reset.md"
