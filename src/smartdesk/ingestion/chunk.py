"""Split a :class:`ParsedDoc` into citable :class:`Chunk` values.

For the walking skeleton this is a single, section-aware splitter: the body is cut at
each level-two (``## ``) heading, and each section becomes one chunk carrying that
heading as its ``section`` so a retrieved chunk cites a precise place in a document.
Any text before the first heading is kept as a leading, section-less chunk. The
type-aware chunk router described in docs/spec.md §6.1 is a later slice.
"""

from pydantic import BaseModel

from smartdesk.ingestion.parse import ParsedDoc
from smartdesk.models import ChunkMetadata

_HEADING_PREFIX = "## "


class Chunk(BaseModel):
    """A unit of indexed, citable text with the metadata needed to cite it."""

    text: str
    metadata: ChunkMetadata


def chunk_doc(doc: ParsedDoc) -> list[Chunk]:
    """Split ``doc`` into one chunk per ``## `` section (preamble kept section-less)."""
    chunks: list[Chunk] = []
    for section, text in _split_sections(doc.body):
        chunks.append(
            Chunk(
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
        )
    return chunks


def _split_sections(body: str) -> list[tuple[str | None, str]]:
    sections: list[tuple[str | None, str]] = []
    heading: str | None = None
    lines: list[str] = []

    def flush() -> None:
        text = "\n".join(lines).strip()
        if text:
            sections.append((heading, text))

    for line in body.splitlines():
        if line.startswith(_HEADING_PREFIX):
            flush()
            heading = line[len(_HEADING_PREFIX) :].strip()
            lines = [line]
        else:
            lines.append(line)
    flush()
    return sections
