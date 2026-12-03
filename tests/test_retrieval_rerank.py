"""Behaviour of the cross-encoder re-ranker and the retrieve-then-rerank cascade.

Offline and deterministic: a tiny hand-built Chroma index with the ``HashingEmbedder`` on
the dense side and an in-memory BM25 corpus, fused by the hybrid and then re-ordered by the
dependency-free :class:`LexicalReranker` — no network call, no model download.
"""

from smartdesk.ingestion.chunk import Chunk
from smartdesk.ingestion.embed import HashingEmbedder
from smartdesk.ingestion.index import ChromaIndex
from smartdesk.models import ChunkMetadata, DocType, Domain, RetrievedChunk
from smartdesk.retrieval.dense import DenseRetriever
from smartdesk.retrieval.hybrid import HybridRetriever
from smartdesk.retrieval.rerank import LexicalReranker, Reranker, RerankRetriever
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


def _hybrid(index: ChromaIndex) -> HybridRetriever:
    embedder = HashingEmbedder()
    index.add(CHUNKS, embedder.embed_documents([c.text for c in CHUNKS]))
    dense = DenseRetriever(embedder=embedder, index=index)
    return HybridRetriever(dense, SparseRetriever(_corpus()))


# --- LexicalReranker ---------------------------------------------------------------------


def test_reranker_scores_full_query_coverage_highest() -> None:
    reranker = LexicalReranker()
    texts = [
        "reset a forgotten password from the self service portal",
        "install the vpn client",
    ]
    scores = reranker.score("reset my forgotten password", texts)
    # Both "reset" and "forgotten" and "password" land in the first chunk; none in the second.
    assert scores[0] > scores[1]
    assert scores == [1.0, 0.0]


def test_reranker_empty_query_scores_zero() -> None:
    # A query of only stop words has no content tokens, so nothing can be ranked by content.
    assert LexicalReranker().score("what is it", ["anything", "else"]) == [0.0, 0.0]


def test_reranker_satisfies_the_protocol() -> None:
    assert isinstance(LexicalReranker(), Reranker)


# --- RerankRetriever (retrieve-then-rerank cascade) --------------------------------------


def test_rerank_surfaces_the_relevant_chunk() -> None:
    retriever = RerankRetriever(_hybrid(ChromaIndex.ephemeral()), LexicalReranker())
    results = retriever.retrieve("reset my forgotten password", k=3)
    assert results[0].metadata.doc_id == "it-password-reset"
    assert [r.rank for r in results] == [1, 2, 3]


def test_rerank_preserves_the_first_stage_score_not_the_reranker_score() -> None:
    index = ChromaIndex.ephemeral()
    hybrid = _hybrid(index)
    retriever = RerankRetriever(hybrid, LexicalReranker())
    question = "reset my forgotten password"
    top = retriever.retrieve(question, k=1)[0]
    # The escalation gate thresholds on this score, so re-ranking must leave it the calibrated
    # dense cosine the hybrid carries — the re-ranker changes order, never the confidence.
    hybrid_top = hybrid.retrieve(question, k=1)[0]
    assert top.metadata.doc_id == hybrid_top.metadata.doc_id
    assert top.score == hybrid_top.score
    assert 0.0 <= top.score <= 1.0


def test_rerank_falls_back_to_first_stage_order_when_reranker_is_indifferent() -> None:
    # An all-stop-word query gives every candidate the same (zero) re-ranker score, so the
    # first-stage (hybrid) order must survive unchanged via the rank tie-break.
    index = ChromaIndex.ephemeral()
    hybrid = _hybrid(index)
    retriever = RerankRetriever(hybrid, LexicalReranker())
    question = "what is it"
    assert [c.metadata.doc_id for c in retriever.retrieve(question, k=3)] == [
        c.metadata.doc_id for c in hybrid.retrieve(question, k=3)
    ]


def test_rerank_returns_at_most_k_and_satisfies_the_retriever_protocol() -> None:
    retriever = RerankRetriever(_hybrid(ChromaIndex.ephemeral()), LexicalReranker())
    results = retriever.retrieve("vpn", k=2)
    assert len(results) == 2
    assert isinstance(results[0], RetrievedChunk)
