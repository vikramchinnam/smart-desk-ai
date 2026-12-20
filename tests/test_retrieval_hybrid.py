"""Behaviour of the sparse BM25 retriever and the RRF hybrid that fuses it with dense.

Offline and deterministic: a tiny hand-built Chroma index with the ``HashingEmbedder`` for
the dense side and an in-memory corpus for BM25, so fusion and lexical scoring are exercised
without a network call.
"""

from smartdesk.ingestion.chunk import Chunk
from smartdesk.ingestion.embed import HashingEmbedder
from smartdesk.ingestion.index import ChromaIndex
from smartdesk.models import ChunkMetadata, DocType, Domain, RetrievedChunk
from smartdesk.retrieval.dense import DenseRetriever
from smartdesk.retrieval.hybrid import HybridRetriever
from smartdesk.retrieval.sparse import SparseRetriever


def _chunk(doc_id: str, text: str, domain: Domain = Domain.IT) -> Chunk:
    return Chunk(
        text=text,
        metadata=ChunkMetadata(
            doc_id=doc_id,
            title=doc_id,
            domain=domain,
            doc_type=DocType.PROCEDURE,
            section="s",
            source=f"{doc_id}.md",
        ),
    )


CHUNKS = [
    _chunk("it-password-reset", "reset a forgotten password from the self service portal"),
    _chunk("it-vpn-setup", "install the GlobalReach VPN client to connect remotely"),
    _chunk("hr-leave-policy", "employees receive twelve days of casual leave per year", Domain.HR),
]


def _corpus() -> list[tuple[str, ChunkMetadata]]:
    return [(c.text, c.metadata) for c in CHUNKS]


# --- sparse (BM25) ----------------------------------------------------------------------


def test_sparse_ranks_the_lexically_matching_chunk_first() -> None:
    sparse = SparseRetriever(_corpus())
    results = sparse.retrieve("how do I reset my forgotten password", k=3)
    assert results[0].metadata.doc_id == "it-password-reset"
    assert [r.rank for r in results] == [1, 2, 3]
    # A rare, verbatim term ("GlobalReach") outscores a chunk with no query-term overlap.
    assert results[0].score > results[-1].score


def test_sparse_rewards_a_rare_verbatim_term() -> None:
    sparse = SparseRetriever(_corpus())
    # "GlobalReach" appears in exactly one chunk; BM25's idf makes it decisive.
    assert sparse.retrieve("GlobalReach client", k=1)[0].metadata.doc_id == "it-vpn-setup"


def test_sparse_returns_at_most_k() -> None:
    sparse = SparseRetriever(_corpus())
    assert len(sparse.retrieve("password", k=2)) == 2


def test_sparse_handles_empty_corpus() -> None:
    assert SparseRetriever([]).retrieve("anything", k=5) == []


# --- hybrid (RRF) -----------------------------------------------------------------------


def _dense(index: ChromaIndex) -> DenseRetriever:
    embedder = HashingEmbedder()
    index.add(CHUNKS, embedder.embed_documents([c.text for c in CHUNKS]))
    return DenseRetriever(embedder=embedder, index=index)


def _hybrid(index: ChromaIndex) -> HybridRetriever:
    return HybridRetriever(_dense(index), SparseRetriever(_corpus()))


def test_hybrid_fuses_both_rankings_to_surface_the_relevant_chunk() -> None:
    hybrid = _hybrid(ChromaIndex.ephemeral())
    results = hybrid.retrieve("reset my forgotten password", k=3)
    assert results[0].metadata.doc_id == "it-password-reset"
    assert [r.rank for r in results] == [1, 2, 3]


def test_hybrid_reports_the_dense_cosine_not_the_rrf_score() -> None:
    index = ChromaIndex.ephemeral()
    dense = _dense(index)
    hybrid = HybridRetriever(dense, SparseRetriever(_corpus()))
    question = "reset my forgotten password"
    top = hybrid.retrieve(question, k=1)[0]
    # The escalation gate thresholds on this score, so it must stay the bounded dense cosine
    # (its value for that same chunk under the dense retriever), never the tiny RRF score.
    dense_top = dense.retrieve(question, k=1)[0]
    assert top.metadata.doc_id == dense_top.metadata.doc_id
    assert top.score == dense_top.score
    assert 0.0 <= top.score <= 1.0


def test_hybrid_satisfies_the_retriever_protocol() -> None:
    hybrid = _hybrid(ChromaIndex.ephemeral())
    assert isinstance(hybrid.retrieve("vpn", k=1)[0], RetrievedChunk)


def test_hybrid_records_each_results_dense_and_bm25_rank() -> None:
    # The live trace reads these to show what BM25 changed versus dense alone.
    index = ChromaIndex.ephemeral()
    dense = _dense(index)
    sparse = SparseRetriever(_corpus())
    question = "GlobalReach VPN client"
    dense_rank = {r.text: r.rank for r in dense.retrieve(question, k=10)}
    sparse_rank = {r.text: r.rank for r in sparse.retrieve(question, k=10)}

    results = HybridRetriever(dense, sparse).retrieve(question, k=3)

    for r in results:
        assert r.dense_rank == dense_rank.get(r.text)
        assert r.sparse_rank == sparse_rank.get(r.text)


def test_retrievers_name_their_mode() -> None:
    index = ChromaIndex.ephemeral()
    assert _dense(index).mode == "dense"
    assert SparseRetriever(_corpus()).mode == "bm25"
    assert _hybrid(ChromaIndex.ephemeral()).mode == "hybrid"


def test_build_retriever_picks_dense_or_hybrid() -> None:
    from smartdesk.wiring import build_retriever

    dense = _dense(ChromaIndex.ephemeral())
    # Switchable per turn; RETRIEVER only sets the mode it starts in.
    assert build_retriever("dense", dense, _corpus()).mode == "dense"
    assert build_retriever("hybrid", dense, _corpus()).mode == "hybrid"
