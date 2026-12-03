"""ChromaDB-backed vector index for chunks.

:class:`ChromaIndex` is a thin wrapper over a single Chroma collection configured for
cosine distance. It hides Chroma's flat-metadata constraints (no ``None`` values, enums
stored as their string values) so callers work in terms of :class:`Chunk` /
:class:`ChunkMetadata`. Chunk ids are stable (``<doc_id>::<ordinal-within-doc>``) and
writes use ``upsert``, so re-running ingestion replaces rather than duplicates.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

import chromadb
from chromadb.api import ClientAPI

from smartdesk.ingestion.chunk import Chunk
from smartdesk.models import ChunkMetadata, DocType, Domain

_COLLECTION = "knowledge_base"
_COSINE = {"hnsw:space": "cosine"}


class ChromaIndex:
    """A cosine-distance Chroma collection of embedded, citable chunks."""

    def __init__(self, client: ClientAPI, name: str = _COLLECTION) -> None:
        self._collection = client.get_or_create_collection(name=name, metadata=_COSINE)

    @classmethod
    def ephemeral(cls, name: str | None = None) -> ChromaIndex:
        """An in-memory index used by tests.

        Chroma's in-memory client is a per-process singleton, so ephemeral indexes get a
        unique collection name by default to keep tests isolated from one another.
        """
        return cls(chromadb.EphemeralClient(), name or f"{_COLLECTION}_{uuid.uuid4().hex}")

    @classmethod
    def persistent(cls, path: str, name: str = _COLLECTION) -> ChromaIndex:
        """An index persisted under ``path`` — the production ingestion target."""
        return cls(chromadb.PersistentClient(path=path), name)

    def add(self, chunks: list[Chunk], embeddings: list[list[float]]) -> None:
        """Upsert ``chunks`` with their precomputed ``embeddings`` (stable ids)."""
        if not chunks:
            return
        self._collection.upsert(
            ids=_ids(chunks),
            embeddings=embeddings,  # type: ignore[arg-type]
            documents=[c.text for c in chunks],
            metadatas=[_to_chroma(c.metadata) for c in chunks],
        )

    def query(self, embedding: list[float], k: int) -> list[tuple[str, ChunkMetadata, float]]:
        """Return the ``k`` nearest ``(text, metadata, cosine_similarity)`` triples."""
        result = self._collection.query(
            query_embeddings=[embedding],  # type: ignore[arg-type]
            n_results=k,
            include=["documents", "metadatas", "distances"],
        )
        documents = (result.get("documents") or [[]])[0]
        metadatas = (result.get("metadatas") or [[]])[0]
        distances = (result.get("distances") or [[]])[0]
        return [
            (text, _from_chroma(meta), 1.0 - float(distance))
            for text, meta, distance in zip(documents, metadatas, distances, strict=True)
        ]

    def count(self) -> int:
        """Number of chunks currently indexed."""
        return self._collection.count()

    def all_chunks(self) -> list[tuple[str, ChunkMetadata]]:
        """Every indexed chunk as ``(text, metadata)`` — the corpus a sparse index reads.

        Dense retrieval queries Chroma per question, but BM25 needs the whole corpus in
        memory to compute term statistics, so :class:`~smartdesk.retrieval.sparse.
        SparseRetriever` is built from this. Order is Chroma's and not meaningful; callers
        rank for themselves.
        """
        got = self._collection.get(include=["documents", "metadatas"])
        documents = got.get("documents") or []
        metadatas = got.get("metadatas") or []
        return [
            (str(text), _from_chroma(meta))
            for text, meta in zip(documents, metadatas, strict=True)
        ]


def _ids(chunks: list[Chunk]) -> list[str]:
    ordinals: dict[str, int] = {}
    ids: list[str] = []
    for chunk in chunks:
        doc_id = chunk.metadata.doc_id
        ordinal = ordinals.get(doc_id, 0)
        ids.append(f"{doc_id}::{ordinal}")
        ordinals[doc_id] = ordinal + 1
    return ids


def _to_chroma(meta: ChunkMetadata) -> dict[str, Any]:
    stored: dict[str, Any] = {
        "doc_id": meta.doc_id,
        "title": meta.title,
        "domain": meta.domain.value,
        "doc_type": meta.doc_type.value,
        "source": meta.source,
    }
    if meta.section is not None:  # Chroma rejects None metadata values.
        stored["section"] = meta.section
    return stored


def _from_chroma(stored: Mapping[str, Any]) -> ChunkMetadata:
    return ChunkMetadata(
        doc_id=str(stored["doc_id"]),
        title=str(stored["title"]),
        domain=Domain(str(stored["domain"])),
        doc_type=DocType(str(stored["doc_type"])),
        section=stored.get("section"),
        source=str(stored["source"]),
    )
