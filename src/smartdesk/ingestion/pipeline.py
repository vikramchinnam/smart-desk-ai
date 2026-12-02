"""The ingestion pipeline: ``source -> parse -> chunk -> embed -> index``.

A single entry point, :func:`ingest_kb`, wires the stages together. It is re-runnable:
chunk ids are stable and writes upsert, so re-ingesting a knowledge base replaces its
chunks rather than duplicating them.
"""

from pathlib import Path

from smartdesk.ingestion.chunk import Chunk, chunk_doc
from smartdesk.ingestion.embed import Embedder
from smartdesk.ingestion.index import ChromaIndex
from smartdesk.ingestion.parse import parse_kb


def ingest_kb(kb_dir: Path | str, embedder: Embedder, index: ChromaIndex) -> int:
    """Parse, chunk, embed, and index every document under ``kb_dir``.

    Returns the number of chunks indexed.
    """
    chunks: list[Chunk] = []
    for doc in parse_kb(kb_dir):
        chunks.extend(chunk_doc(doc))
    if not chunks:
        return 0
    embeddings = embedder.embed_documents([chunk.text for chunk in chunks])
    index.add(chunks, embeddings)
    return len(chunks)
