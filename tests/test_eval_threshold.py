"""Behaviour of the escalation threshold sweep: confusion math and T selection.

Offline and deterministic — metrics are computed from hand-set top scores, and the
end-to-end sweep runs over a tiny real Chroma index built with the ``HashingEmbedder``,
so no network call is made.
"""

from smartdesk.eval.threshold import (
    ScoredQuestion,
    ThresholdPoint,
    choose_threshold,
    evaluate_threshold,
    format_report,
    score_at,
    top_scores,
)
from smartdesk.ingestion.chunk import Chunk
from smartdesk.ingestion.embed import HashingEmbedder
from smartdesk.ingestion.index import ChromaIndex
from smartdesk.models import ChunkMetadata, DocType, Domain, GoldQuestion, RetrievedChunk
from smartdesk.retrieval.dense import DenseRetriever


def _scored(answerable: bool, top_score: float) -> ScoredQuestion:
    return ScoredQuestion(answerable=answerable, top_score=top_score)


def _point(
    *, t: float, f1: float, hallucination_rate: float, over_escalation_rate: float
) -> ThresholdPoint:
    """A ThresholdPoint with only the fields the chooser's sort key reads set meaningfully."""
    return ThresholdPoint(
        t=t,
        tp=0,
        fp=0,
        fn=0,
        tn=0,
        precision=0.0,
        recall=0.0,
        f1=f1,
        hallucination_rate=hallucination_rate,
        over_escalation_rate=over_escalation_rate,
    )


def test_score_at_classifies_each_quadrant_of_the_confusion_matrix() -> None:
    # One of each: unanswerable+escalated (TP), unanswerable+answered (FN),
    # answerable+escalated (FP), answerable+answered (TN), at T=0.40.
    scored = [
        _scored(answerable=False, top_score=0.10),  # escalated -> TP
        _scored(answerable=False, top_score=0.90),  # answered  -> FN (hallucination risk)
        _scored(answerable=True, top_score=0.10),  # escalated -> FP (over-escalation)
        _scored(answerable=True, top_score=0.90),  # answered  -> TN
    ]
    p = score_at(scored, 0.40)
    assert (p.tp, p.fn, p.fp, p.tn) == (1, 1, 1, 1)
    assert p.precision == 0.5  # 1 / (1 + 1)
    assert p.recall == 0.5  # 1 / (1 + 1)
    assert p.f1 == 0.5
    assert p.hallucination_rate == 0.5  # 1 unanswerable answered of 2
    assert p.over_escalation_rate == 0.5  # 1 answerable escalated of 2


def test_escalation_uses_strict_below_threshold_matching_the_score_gate() -> None:
    # A top score exactly at T clears the gate (answered), like `score >= min_score`.
    scored = [_scored(answerable=True, top_score=0.40)]
    assert score_at(scored, 0.40).tn == 1  # answered, not escalated
    assert score_at(scored, 0.41).fp == 1  # now below T -> escalated


def test_raising_t_is_monotonic_recall_up_hallucination_down() -> None:
    scored = [
        _scored(answerable=False, top_score=0.30),
        _scored(answerable=False, top_score=0.50),
    ]
    low, high = score_at(scored, 0.40), score_at(scored, 0.60)
    assert low.recall < high.recall
    assert low.hallucination_rate > high.hallucination_rate


def test_choose_threshold_picks_the_lowest_t_on_the_max_f1_plateau() -> None:
    # One negative at 0.35 and one positive at 0.45: any T in (0.35, 0.45] perfectly
    # separates (F1 = 1). The chooser takes the gentlest (lowest) such T.
    scored = [
        _scored(answerable=False, top_score=0.35),
        _scored(answerable=True, top_score=0.45),
    ]
    thresholds = tuple(round(i * 0.05, 2) for i in range(0, 13))  # 0.00..0.60
    report = evaluate_threshold(
        [_q("neg", "x", answerable=False), _q("pos", "y", answerable=True)],
        _ScriptedRetriever(scored),
        thresholds=thresholds,
    )
    # Perfect separation is reached first at 0.40 (>0.35, <=0.45).
    assert report.chosen_t == 0.40
    chosen = next(p for p in report.points if p.t == report.chosen_t)
    assert chosen.f1 == 1.0
    assert chosen.hallucination_rate == 0.0
    assert chosen.over_escalation_rate == 0.0


def test_choose_threshold_prefers_safety_when_f1_ties() -> None:
    # Two thresholds with identical F1 but different hallucination: the safer one wins,
    # even though it is the higher threshold (so the low-T tie-break never applies).
    risky = _point(t=0.30, f1=0.8, hallucination_rate=0.2, over_escalation_rate=0.0)
    safe = _point(t=0.50, f1=0.8, hallucination_rate=0.0, over_escalation_rate=0.2)
    assert choose_threshold([risky, safe]) == 0.50


def test_top_scores_reads_the_rank_one_score_over_a_real_index() -> None:
    retriever = _real_retriever()
    scored = top_scores(
        retriever,
        [
            _q("pos", "reset my forgotten password", answerable=True),
            _q("neg", "where do I park my car", answerable=False),
        ],
    )
    assert [s.answerable for s in scored] == [True, False]
    # The on-topic question scores strictly higher than the deliberate gap.
    assert scored[0].top_score > scored[1].top_score


def test_format_report_marks_the_chosen_threshold_and_lists_every_row() -> None:
    scored = [
        _scored(answerable=False, top_score=0.20),
        _scored(answerable=True, top_score=0.60),
    ]
    report = evaluate_threshold(
        [_q("neg", "x", answerable=False), _q("pos", "y", answerable=True)],
        _ScriptedRetriever(scored),
        thresholds=(0.20, 0.40, 0.60),
    )
    text = format_report(report)
    assert "Escalation threshold sweep" in text
    assert "Halluc" in text and "OverEsc" in text
    assert "<- chosen" in text
    assert f"Chosen T = {report.chosen_t:.2f}" in text
    for t in (0.20, 0.40, 0.60):
        assert f"{t:>5.2f}" in text


# --- helpers -------------------------------------------------------------------------


def _q(id_: str, question: str, *, answerable: bool) -> GoldQuestion:
    return GoldQuestion(
        id=id_,
        question=question,
        category="IT",
        answerable=answerable,
        relevant_doc_ids=["doc"] if answerable else [],
    )


class _ScriptedRetriever:
    """Returns a chunk whose score is the next scripted top score, for pure-metric tests."""

    def __init__(self, scored: list[ScoredQuestion]) -> None:
        self._scores = [s.top_score for s in scored]
        self._i = 0

    def retrieve(self, question: str, k: int = 5) -> list[RetrievedChunk]:
        score = self._scores[self._i]
        self._i += 1
        return [
            RetrievedChunk(
                text="t",
                metadata=ChunkMetadata(
                    doc_id="doc",
                    title="doc",
                    domain=Domain.IT,
                    doc_type=DocType.PROCEDURE,
                    section="s",
                    source="doc.md",
                ),
                score=score,
                rank=1,
            )
        ]


def _real_retriever() -> DenseRetriever:
    chunks = [
        _chunk("it-password-reset", "reset a forgotten password from the portal"),
        _chunk("hr-leave-policy", "twelve days of casual leave per calendar year"),
    ]
    index = ChromaIndex.ephemeral()
    embedder = HashingEmbedder()
    index.add(chunks, embedder.embed_documents([c.text for c in chunks]))
    return DenseRetriever(embedder=embedder, index=index)


def _chunk(doc_id: str, text: str) -> Chunk:
    return Chunk(
        text=text,
        metadata=ChunkMetadata(
            doc_id=doc_id,
            title=doc_id,
            domain=Domain.IT,
            doc_type=DocType.PROCEDURE,
            section="s",
            source=f"{doc_id}.md",
        ),
    )
