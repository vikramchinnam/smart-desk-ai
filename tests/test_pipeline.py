"""Behavior of the ingestion pipeline at the ingest_kb seam."""

from pathlib import Path

from smartdesk.ingestion.embed import HashingEmbedder
from smartdesk.ingestion.index import ChromaIndex
from smartdesk.ingestion.pipeline import ingest_kb

# A policy: the heading-aware router makes one chunk per short "## " section.
DOC = """\
---
doc_id: hr-leave-policy
title: Leave Policy
domain: HR
doc_type: policy
---

## Casual leave

Twelve days per year.

## Sick leave

Eight days per year.
"""


def test_ingest_kb_indexes_every_chunk_and_reports_the_count(tmp_path: Path) -> None:
    (tmp_path / "hr").mkdir()
    (tmp_path / "hr" / "leave-policy.md").write_text(DOC, encoding="utf-8")
    index = ChromaIndex.ephemeral()

    indexed = ingest_kb(tmp_path, embedder=HashingEmbedder(), index=index)

    assert indexed == 2  # two short "## " sections -> two chunks
    assert index.count() == 2
