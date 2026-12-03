"""Behavior of dense retrieval at the DenseRetriever seam, over a real Chroma index."""

from pathlib import Path

from smartdesk.ingestion.chunk import Chunk
from smartdesk.ingestion.embed import HashingEmbedder
from smartdesk.ingestion.index import ChromaIndex
from smartdesk.models import ChunkMetadata, DocType, Domain
from smartdesk.retrieval.dense import DenseRetriever


def _chunk(doc_id: str, domain: Domain, doc_type: DocType, section: str, text: str) -> Chunk:
    return Chunk(
        text=text,
        metadata=ChunkMetadata(
            doc_id=doc_id,
            title=doc_id,
            domain=domain,
            doc_type=doc_type,
            section=section,
            source=f"{doc_id}.md",
        ),
    )


CHUNKS = [
    _chunk(
        "it-password-reset", Domain.IT, DocType.PROCEDURE, "Reset",
        "To reset a forgotten password visit the self service password portal.",
    ),
    _chunk(
        "it-vpn-setup", Domain.IT, DocType.PROCEDURE, "Install",
        "Install the GlobalReach VPN client to connect remotely to internal systems.",
    ),
    _chunk(
        "hr-leave-policy", Domain.HR, DocType.POLICY, "Casual leave",
        "Employees receive twelve days of casual leave per calendar year.",
    ),
]


def _retriever(index: ChromaIndex) -> DenseRetriever:
    embedder = HashingEmbedder()
    index.add(CHUNKS, embedder.embed_documents([c.text for c in CHUNKS]))
    return DenseRetriever(embedder=embedder, index=index)


def test_retrieve_ranks_the_relevant_chunk_first() -> None:
    retriever = _retriever(ChromaIndex.ephemeral())
    results = retriever.retrieve("how do I reset my forgotten password", k=3)
    assert results[0].metadata.doc_id == "it-password-reset"
    assert [r.rank for r in results] == [1, 2, 3]
    assert 0.0 <= results[0].score <= 1.0
    assert results[0].score > results[-1].score


def test_off_topic_query_scores_below_an_on_topic_query() -> None:
    retriever = _retriever(ChromaIndex.ephemeral())
    on_topic = retriever.retrieve("reset my forgotten password", k=1)[0].score
    off_topic = retriever.retrieve("where do I park my car at the office", k=1)[0].score
    # The deliberate gap: nothing in the index is about parking, so its best score is far
    # lower — this is the signal the grounding gate thresholds on.
    assert off_topic < on_topic


def test_index_persists_across_reopen(tmp_path: Path) -> None:
    path = str(tmp_path / "chroma")
    _retriever(ChromaIndex.persistent(path))

    reopened = ChromaIndex.persistent(path)
    assert reopened.count() == len(CHUNKS)
    retriever = DenseRetriever(embedder=HashingEmbedder(), index=reopened)
    assert retriever.retrieve("reset my forgotten password", k=1)[0].metadata.doc_id == (
        "it-password-reset"
    )


def test_all_chunks_returns_the_full_corpus_for_sparse_indexing() -> None:
    index = ChromaIndex.ephemeral()
    embedder = HashingEmbedder()
    index.add(CHUNKS, embedder.embed_documents([c.text for c in CHUNKS]))
    corpus = index.all_chunks()
    assert len(corpus) == len(CHUNKS)
    assert {meta.doc_id for _text, meta in corpus} == {c.metadata.doc_id for c in CHUNKS}
    texts = {text for text, _meta in corpus}
    assert texts == {c.text for c in CHUNKS}


def test_reingesting_the_same_chunks_is_idempotent() -> None:
    index = ChromaIndex.ephemeral()
    embedder = HashingEmbedder()
    embeddings = embedder.embed_documents([c.text for c in CHUNKS])
    index.add(CHUNKS, embeddings)
    index.add(CHUNKS, embeddings)
    assert index.count() == len(CHUNKS)
