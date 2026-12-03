"""Retrieval evaluation: Hit@k and MRR over the doc-level gold set.

This is the measuring instrument for retrieval quality and the **control** every later
retrieval change (hybrid, re-ranker) is measured against. It scores only the answerable
gold questions (those with ``relevant_doc_ids``); the unanswerable negatives belong to the
threshold/escalation evaluation (T6).

Labels are at the document level, but the retriever returns *chunks* (a document may
contribute several). So for each question we retrieve a pool of chunks, collapse them to a
ranked list of unique ``doc_id``s (keeping each document at its best — first — rank), and
then:

* **Hit@k** — 1 if any relevant document appears within the first ``k`` documents, else 0.
* **Reciprocal rank@k** — ``1 / rank`` of the first relevant document if it is within the
  first ``k`` documents, else 0.

**Hit@k** and **MRR@k** are the means of those two quantities over the scored questions,
reported overall and per category at ``k`` in ``{1, 3, 5, 10}``.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Protocol

from pydantic import BaseModel

from smartdesk.eval.gold import answerable
from smartdesk.models import GoldQuestion, RetrievedChunk

K_VALUES: tuple[int, ...] = (1, 3, 5, 10)

# Chunks to pull per question before collapsing to documents. Must be comfortably larger
# than max(K_VALUES) because several chunks can share a doc_id, so N chunks yield fewer
# than N distinct documents.
_DEFAULT_POOL = 50


class Retriever(Protocol):
    """The retrieval seam the evaluation scores — satisfied by ``DenseRetriever``."""

    def retrieve(self, question: str, k: int = ...) -> list[RetrievedChunk]: ...


class Metrics(BaseModel):
    """Hit@k and MRR@k for one group of questions, keyed by ``k``."""

    n: int
    hit_at_k: dict[int, float]
    mrr_at_k: dict[int, float]


class RetrievalReport(BaseModel):
    """The full evaluation: overall and per-category metrics, plus corpus counts."""

    k_values: list[int]
    overall: Metrics
    by_category: dict[str, Metrics]
    scored: int
    unanswerable: int


def ranked_doc_ids(retriever: Retriever, question: str, pool: int = _DEFAULT_POOL) -> list[str]:
    """Retrieve a chunk pool and collapse it to unique ``doc_id``s in best-rank order."""
    seen: set[str] = set()
    ordered: list[str] = []
    for chunk in retriever.retrieve(question, k=pool):
        doc_id = chunk.metadata.doc_id
        if doc_id not in seen:
            seen.add(doc_id)
            ordered.append(doc_id)
    return ordered


def _first_relevant_rank(ranked: list[str], relevant: set[str]) -> int | None:
    """1-based rank of the first relevant document in ``ranked``, or ``None`` if absent."""
    for rank, doc_id in enumerate(ranked, start=1):
        if doc_id in relevant:
            return rank
    return None


def _aggregate(ranks: list[int | None], k_values: tuple[int, ...]) -> Metrics:
    """Turn per-question first-relevant ranks into Hit@k / MRR@k means."""
    n = len(ranks)
    hit: dict[int, float] = {}
    mrr: dict[int, float] = {}
    for k in k_values:
        within = [r for r in ranks if r is not None and r <= k]
        hit[k] = len(within) / n if n else 0.0
        mrr[k] = sum(1.0 / r for r in within) / n if n else 0.0
    return Metrics(n=n, hit_at_k=hit, mrr_at_k=mrr)


def evaluate_retrieval(
    questions: list[GoldQuestion],
    retriever: Retriever,
    k_values: tuple[int, ...] = K_VALUES,
    pool: int = _DEFAULT_POOL,
) -> RetrievalReport:
    """Score ``retriever`` against the gold set, overall and per category."""
    scored = answerable(questions)
    ranks_overall: list[int | None] = []
    ranks_by_category: dict[str, list[int | None]] = defaultdict(list)
    for q in scored:
        ranked = ranked_doc_ids(retriever, q.question, pool=pool)
        rank = _first_relevant_rank(ranked, set(q.relevant_doc_ids))
        ranks_overall.append(rank)
        ranks_by_category[q.category].append(rank)
    return RetrievalReport(
        k_values=list(k_values),
        overall=_aggregate(ranks_overall, k_values),
        by_category={
            category: _aggregate(ranks, k_values)
            for category, ranks in sorted(ranks_by_category.items())
        },
        scored=len(scored),
        unanswerable=sum(1 for q in questions if not q.answerable),
    )


def format_report(report: RetrievalReport, title: str = "Dense retrieval baseline") -> str:
    """Render a :class:`RetrievalReport` as an aligned terminal table.

    ``title`` names the retriever tier being scored (dense / sparse / hybrid) so the same
    renderer labels every rung of the §6.2 ladder.
    """
    lines = [
        f"{title} — {report.scored} answerable questions scored "
        f"({report.unanswerable} unanswerable negatives excluded).",
    ]

    def _block(title: str, metrics: Metrics) -> None:
        lines.append("")
        lines.append(f"{title} (n={metrics.n})")
        lines.append(f"  {'k':>3}  {'Hit@k':>7}  {'MRR@k':>7}")
        for k in report.k_values:
            lines.append(f"  {k:>3}  {metrics.hit_at_k[k]:>7.3f}  {metrics.mrr_at_k[k]:>7.3f}")

    _block("Overall", report.overall)
    for category, metrics in report.by_category.items():
        _block(category, metrics)
    return "\n".join(lines)
