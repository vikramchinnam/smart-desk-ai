"""Split a :class:`ParsedDoc` into citable :class:`Chunk` values.

A **type-aware chunk router** dispatches on ``doc_type`` (docs/spec.md §6.1), because the
best way to cut a document depends on its shape:

* ``procedure`` → the whole document as one chunk, so numbered steps are never split
  across chunks.
* ``faq`` → one chunk per ``## question`` section (question + answer stay together).
* ``policy`` → heading-aware: one chunk per ``## `` section, and any section longer than
  the target size is split into overlapping windows so a passage that straddles a window
  boundary is still retrievable from at least one chunk.
* ``table`` → a whole-table chunk (the raw Markdown, kept intact) **plus** one
  self-contained sentence per data row, so a single-row lookup matches without the reader
  having to parse the whole table.

Every chunk carries the document's identity metadata (``doc_id``, ``title``, ``domain``,
``doc_type``, ``section``, ``source``) so it is directly citable.

Section size is measured in words as a lightweight proxy for tokens; the spec's "~300–500
tokens, ~60-token overlap" maps to the word budgets below.
"""

from pydantic import BaseModel

from smartdesk.ingestion.parse import ParsedDoc
from smartdesk.models import ChunkMetadata, DocType

_HEADING_PREFIX = "## "
_MAX_WORDS = 350
_OVERLAP_WORDS = 60


class Chunk(BaseModel):
    """A unit of indexed, citable text with the metadata needed to cite it."""

    text: str
    metadata: ChunkMetadata


def chunk_doc(doc: ParsedDoc) -> list[Chunk]:
    """Route ``doc`` to the splitter for its ``doc_type`` and return citable chunks."""
    splitter = {
        DocType.PROCEDURE: _chunk_whole,
        DocType.FAQ: _chunk_per_section,
        DocType.POLICY: _chunk_policy,
        DocType.TABLE: _chunk_table,
    }[doc.doc_type]
    return splitter(doc)


def _chunk_whole(doc: ParsedDoc) -> list[Chunk]:
    return [_chunk(doc, doc.body.strip(), section=None)]


def _chunk_per_section(doc: ParsedDoc) -> list[Chunk]:
    return [_chunk(doc, _with_heading(h, c), section=h) for h, c in _split_sections(doc.body)]


def _chunk_policy(doc: ParsedDoc) -> list[Chunk]:
    chunks: list[Chunk] = []
    for heading, content in _split_sections(doc.body):
        words = content.split()
        if len(words) <= _MAX_WORDS:
            chunks.append(_chunk(doc, _with_heading(heading, content), section=heading))
            continue
        for window in _windows(words, _MAX_WORDS, _OVERLAP_WORDS):
            chunks.append(_chunk(doc, _with_heading(heading, " ".join(window)), section=heading))
    return chunks


def _chunk_table(doc: ParsedDoc) -> list[Chunk]:
    chunks: list[Chunk] = []
    for heading, content in _split_sections(doc.body):
        chunks.append(_chunk(doc, _with_heading(heading, content), section=heading))
        for row in _table_rows(content):
            chunks.append(_chunk(doc, _serialize_row(doc.title, heading, row), section=heading))
    return chunks


def _chunk(doc: ParsedDoc, text: str, section: str | None) -> Chunk:
    return Chunk(
        text=text,
        metadata=ChunkMetadata(
            doc_id=doc.doc_id,
            title=doc.title,
            domain=doc.domain,
            doc_type=doc.doc_type,
            section=section,
            source=doc.source,
        ),
    )


def _with_heading(heading: str | None, content: str) -> str:
    return f"{_HEADING_PREFIX}{heading}\n\n{content}" if heading else content


def _windows(words: list[str], size: int, overlap: int) -> list[list[str]]:
    step = size - overlap
    windows: list[list[str]] = []
    for start in range(0, len(words), step):
        windows.append(words[start : start + size])
        if start + size >= len(words):
            break  # this window reached the end; a further one would only repeat the overlap
    return windows


def _split_sections(body: str) -> list[tuple[str | None, str]]:
    """Cut ``body`` at each ``## `` heading, returning (heading, content-without-heading)."""
    sections: list[tuple[str | None, str]] = []
    heading: str | None = None
    lines: list[str] = []

    def flush() -> None:
        content = "\n".join(lines).strip()
        if content or heading is not None:
            sections.append((heading, content))

    for line in body.splitlines():
        if line.startswith(_HEADING_PREFIX):
            flush()
            heading = line[len(_HEADING_PREFIX) :].strip()
            lines = []
        else:
            lines.append(line)
    flush()
    return sections


def _table_rows(content: str) -> list[dict[str, str]]:
    """Parse the first Markdown table in ``content`` into a list of {header: cell} rows."""
    table = [ln.strip() for ln in content.splitlines() if ln.strip().startswith("|")]
    if len(table) < 2:
        return []
    header = _cells(table[0])
    rows: list[dict[str, str]] = []
    for line in table[1:]:
        cells = _cells(line)
        if all(set(c) <= {"-", ":"} for c in cells):
            continue  # the |---|---| separator row
        # Zip header to cells; a ragged row (more/fewer cells than headers) keeps the
        # columns they share rather than failing — malformed tables degrade, not crash.
        rows.append({header[i]: cells[i] for i in range(min(len(header), len(cells)))})
    return rows


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _serialize_row(title: str, heading: str | None, row: dict[str, str]) -> str:
    where = f"{title} — {heading}" if heading else title
    pairs = "; ".join(f"{key}: {value}" for key, value in row.items())
    return f"{where}. {pairs}."
