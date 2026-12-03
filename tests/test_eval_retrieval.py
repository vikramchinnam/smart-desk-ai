"""Behaviour of the retrieval evaluation: Hit@k / MRR math over a real Chroma index.

Offline and deterministic — a tiny hand-built index with the ``HashingEmbedder`` plus
in-test gold questions, so the metric arithmetic is exercised without a network call.
"""

from smartdesk.eval.retrieval import (
    _aggregate,
    _first_relevant_rank,
    evaluate_retrieval,
    format_report,
    ranked_doc_ids,
)
from smartdesk.ingestion.chunk import Chunk
from smartdesk.ingestion.embed import HashingEmbedder
from smartdesk.ingestion.index import ChromaIndex
from smartdesk.models import ChunkMetadata, DocType, Domain, GoldQuestion
from smartdesk.retrieval.dense import DenseRetriever


def _chunk(doc_id: str, domain: Domain, text: str) -> Chunk:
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


# Two documents, the password one split into two chunks so doc-level collapsing is tested.
CHUNKS = [
    _chunk("it-password-reset", Domain.IT, "reset a forgotten password from the portal"),
    _chunk("it-password-reset", Domain.IT, "password portal link expires after fifteen minutes"),
    _chunk("hr-leave-policy", Domain.HR, "twelve days of casual leave per calendar year"),
]


def _retriever() -> DenseRetriever:
    index = ChromaIndex.ephemeral()
    embedder = HashingEmbedder()
    index.add(CHUNKS, embedder.embed_documents([c.text for c in CHUNKS]))
    return DenseRetriever(embedder=embedder, index=index)


def _gold(id_: str, question: str, category: str, docs: list[str]) -> GoldQuestion:
    return GoldQuestion(
        id=id_, question=question, category=category, answerable=True, relevant_doc_ids=docs
    )


def test_ranked_doc_ids_collapses_chunks_to_unique_docs_in_rank_order() -> None:
    ranked = ranked_doc_ids(_retriever(), "reset my forgotten password", pool=10)
    # Both password chunks collapse to one doc id, kept at its best rank (first).
    assert ranked[0] == "it-password-reset"
    assert ranked.count("it-password-reset") == 1
    assert set(ranked) == {"it-password-reset", "hr-leave-policy"}


def test_first_relevant_rank_finds_first_match_or_none() -> None:
    assert _first_relevant_rank(["a", "b", "c"], {"b"}) == 2
    assert _first_relevant_rank(["a", "b"], {"z"}) is None


def test_aggregate_rewards_top_rank_and_is_monotonic_in_k() -> None:
    # Ranks: one hit at rank 1, one at rank 3, one never found.
    metrics = _aggregate([1, 3, None], (1, 3, 5, 10))
    assert metrics.n == 3
    assert metrics.hit_at_k[1] == 1 / 3  # only the rank-1 question
    assert metrics.hit_at_k[3] == 2 / 3  # rank-1 and rank-3 questions
    assert metrics.hit_at_k[5] == 2 / 3  # the third is never retrieved
    assert metrics.hit_at_k[1] <= metrics.hit_at_k[3] <= metrics.hit_at_k[10]
    # MRR@3 = (1/1 + 1/3) / 3
    assert metrics.mrr_at_k[3] == (1.0 + 1.0 / 3) / 3


def test_evaluate_retrieval_scores_overall_and_per_category() -> None:
    questions = [
        _gold("q1", "how do I reset my forgotten password", "IT", ["it-password-reset"]),
        _gold("q2", "how many casual leave days per year", "HR", ["hr-leave-policy"]),
        # Unanswerable negative: excluded from scoring entirely.
        GoldQuestion(
            id="q3",
            question="where do I park",
            category="HR",
            answerable=False,
            relevant_doc_ids=[],
        ),
    ]
    report = evaluate_retrieval(questions, _retriever())
    assert report.scored == 2
    assert report.unanswerable == 1
    # Both on-topic questions retrieve their one relevant doc at rank 1.
    assert report.overall.hit_at_k[1] == 1.0
    assert report.overall.mrr_at_k[1] == 1.0
    assert set(report.by_category) == {"IT", "HR"}
    assert report.by_category["IT"].n == 1


def test_format_report_renders_every_k_and_group() -> None:
    questions = [_gold("q1", "reset my forgotten password", "IT", ["it-password-reset"])]
    text = format_report(evaluate_retrieval(questions, _retriever()))
    assert "Dense retrieval baseline" in text
    assert "Overall" in text
    assert "Hit@k" in text and "MRR@k" in text
    for k in (1, 3, 5, 10):
        assert f"  {k:>3}" in text
