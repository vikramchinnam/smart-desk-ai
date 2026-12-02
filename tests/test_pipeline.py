"""Behavior of the ingestion pipeline at the ingest_kb seam."""

from pathlib import Path

from smartdesk.ingestion.embed import HashingEmbedder
from smartdesk.ingestion.index import ChromaIndex
from smartdesk.ingestion.pipeline import ingest_kb

DOC = """\
---
doc_id: it-password-reset
title: Resetting Your Password
domain: IT
doc_type: procedure
---

## Reset

Visit the self service password portal.

## Locked out

Call extension 2020.
"""


def test_ingest_kb_indexes_every_chunk_and_reports_the_count(tmp_path: Path) -> None:
    (tmp_path / "it").mkdir()
    (tmp_path / "it" / "password-reset.md").write_text(DOC, encoding="utf-8")
    index = ChromaIndex.ephemeral()

    indexed = ingest_kb(tmp_path, embedder=HashingEmbedder(), index=index)

    assert indexed == 2  # two "## " sections -> two chunks
    assert index.count() == 2
