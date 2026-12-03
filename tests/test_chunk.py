"""Behavior of the type-aware chunk router at the chunk_doc seam (docs/spec.md §6.1)."""

from smartdesk.ingestion.chunk import chunk_doc
from smartdesk.ingestion.parse import ParsedDoc
from smartdesk.models import DocType, Domain


def _doc(body: str, doc_type: DocType, title: str = "A Doc") -> ParsedDoc:
    return ParsedDoc(
        doc_id="d1",
        title=title,
        domain=Domain.IT,
        doc_type=doc_type,
        source="it/d1.md",
        body=body,
    )


# --- procedure -> one whole chunk (never split steps) ---

def test_procedure_is_one_whole_chunk() -> None:
    doc = _doc("## Step group A\n\ndo a\n\n## Step group B\n\ndo b", DocType.PROCEDURE)
    chunks = chunk_doc(doc)
    assert len(chunks) == 1
    assert "do a" in chunks[0].text and "do b" in chunks[0].text


# --- faq -> one chunk per Q&A pair ---

def test_faq_is_one_chunk_per_pair() -> None:
    doc = _doc("## Q one?\n\nA one.\n\n## Q two?\n\nA two.", DocType.FAQ)
    chunks = chunk_doc(doc)
    assert [c.metadata.section for c in chunks] == ["Q one?", "Q two?"]
    assert "A one." in chunks[0].text


# --- policy -> heading-aware; small sections one chunk each, big sections windowed ---

def test_policy_small_sections_are_one_chunk_each() -> None:
    doc = _doc("## Casual leave\n\n12 days.\n\n## Sick leave\n\n8 days.", DocType.POLICY)
    chunks = chunk_doc(doc)
    assert [c.metadata.section for c in chunks] == ["Casual leave", "Sick leave"]
    assert "12 days." in chunks[0].text


def test_policy_large_section_is_split_with_overlap() -> None:
    words = " ".join(f"word{i}" for i in range(400))
    chunks = chunk_doc(_doc(f"## Big\n\n{words}", DocType.POLICY))
    assert len(chunks) >= 2
    assert all(c.metadata.section == "Big" for c in chunks)
    # No content is lost, and consecutive windows overlap.
    assert "word0" in chunks[0].text
    assert "word399" in chunks[-1].text
    overlap = set(chunks[0].text.split()) & set(chunks[1].text.split())
    assert any(w.startswith("word") for w in overlap)


def test_policy_windows_do_not_emit_a_degenerate_trailing_chunk() -> None:
    # 600 words with max=350/overlap=60 (step 290) covers [0:350] then [290:600]; a third
    # window at 580 would be a tiny tail already inside the overlap — it must not appear.
    words = " ".join(f"word{i}" for i in range(600))
    chunks = chunk_doc(_doc(f"## Big\n\n{words}", DocType.POLICY))
    assert len(chunks) == 2
    assert "word599" in chunks[-1].text
    assert len(chunks[-1].text.split()) > 100  # the last chunk carries real content


# --- table -> one serialized sentence per row, plus a whole-table chunk ---

def test_table_yields_row_chunks_and_a_whole_table_chunk() -> None:
    body = "## Plans\n\nOur tiers.\n\n| Tier | Price |\n|---|---|\n| Basic | $10 |\n| Pro | $20 |"
    chunks = chunk_doc(_doc(body, DocType.TABLE))

    whole = [c for c in chunks if "|" in c.text]
    rows = [c for c in chunks if "|" not in c.text]
    assert len(whole) == 1  # the whole-table chunk keeps the raw table
    assert len(rows) == 2  # one self-contained sentence per data row
    assert any("Basic" in c.text and "$10" in c.text for c in rows)
    assert any("Pro" in c.text and "$20" in c.text for c in rows)
    assert all(c.metadata.section == "Plans" for c in chunks)


# --- every chunk is citable regardless of type ---

def test_every_chunk_carries_citable_metadata() -> None:
    doc = _doc("## Q?\n\nAnswer.", DocType.FAQ)
    for chunk in chunk_doc(doc):
        assert chunk.metadata.doc_id == "d1"
        assert chunk.metadata.domain is Domain.IT
        assert chunk.metadata.doc_type is DocType.FAQ
        assert chunk.metadata.source == "it/d1.md"
