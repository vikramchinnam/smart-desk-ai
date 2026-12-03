"""Threshold evaluation: sweep the escalation threshold T and tune it (docs/spec.md §8.2).

The grounding gate (:mod:`smartdesk.agent.answer`) escalates when the top retrieval score
is below a threshold ``T`` **or** the LLM self-assesses the context as insufficient. This
module tunes the *score* half: it sweeps ``T`` over the gold set and, at each value,
reports how well the score gate alone separates answerable questions from the deliberate
GAPS negatives.

The confidence signal is the **top-1 retrieval score**: the score gate answers a question
iff at least one retrieved chunk clears ``T``, i.e. iff the top score is ``>= T``. So a
question is treated as *escalated* at ``T`` exactly when its top score is ``< T`` — the
same decision :func:`~smartdesk.agent.answer.answer_question` makes.

Escalation is the positive class. Against the gold labels (answerable → should answer,
unanswerable → should escalate):

* **TP** unanswerable and escalated   * **FP** answerable but escalated (over-escalation)
* **FN** unanswerable but answered (a hallucination risk)   * **TN** answerable and answered

From these, per threshold:

* **escalation precision** ``TP / (TP + FP)`` — of what we escalated, how much truly needed it.
* **escalation recall** ``TP / (TP + FN)`` — of what should escalate, how much we caught.
* **F1** — their harmonic mean, the single number the threshold is chosen to maximise.
* **hallucination rate** ``FN / unanswerable`` — unanswerable questions answered anyway
  (``1 - recall``); the safety metric the score gate exists to drive down.
* **over-escalation rate** ``FP / answerable`` — answerable questions needlessly refused.

The LLM self-assessment gate is a second line of defence applied at runtime, *below* ``T``;
it is not exercised here because it needs model calls and is non-deterministic. Tuning the
deterministic score gate alone keeps this evaluation cheap and reproducible, and any
hallucination the score gate lets through can still be caught by the LLM gate — so the
score-gate hallucination rate is an **upper bound** on the combined system's.
"""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel

from smartdesk.models import GoldQuestion, RetrievedChunk

# Thresholds swept by default: 0.00 to 0.60 in steps of 0.02. Cosine scores from
# text-embedding-3-small land comfortably inside this band, and the step is fine enough to
# resolve the answerable/unanswerable boundary.
THRESHOLDS: tuple[float, ...] = tuple(round(i * 0.02, 2) for i in range(0, 31))


class Retriever(Protocol):
    """The retrieval seam the evaluation scores — satisfied by ``DenseRetriever``."""

    def retrieve(self, question: str, k: int = ...) -> list[RetrievedChunk]: ...


class ScoredQuestion(BaseModel):
    """A gold question reduced to the two things the sweep needs: label and top score."""

    answerable: bool
    top_score: float


class ThresholdPoint(BaseModel):
    """Escalation metrics for the score gate at one threshold ``t``."""

    t: float
    tp: int
    fp: int
    fn: int
    tn: int
    precision: float
    recall: float
    f1: float
    hallucination_rate: float
    over_escalation_rate: float


class ThresholdReport(BaseModel):
    """A full sweep: one point per threshold, the chosen ``T``, and corpus counts."""

    points: list[ThresholdPoint]
    chosen_t: float
    answerable: int
    unanswerable: int


def top_scores(retriever: Retriever, questions: list[GoldQuestion]) -> list[ScoredQuestion]:
    """Retrieve each question once and keep its top-1 score (0.0 if nothing is retrieved)."""
    scored: list[ScoredQuestion] = []
    for q in questions:
        hits = retriever.retrieve(q.question, k=1)
        top = hits[0].score if hits else 0.0
        scored.append(ScoredQuestion(answerable=q.answerable, top_score=top))
    return scored


def score_at(scored: list[ScoredQuestion], t: float) -> ThresholdPoint:
    """Build the confusion matrix and escalation metrics at threshold ``t``.

    A question is escalated when its top score is strictly below ``t`` (matching the score
    gate, which keeps only chunks with ``score >= t``). Escalation is the positive class.
    """
    tp = fp = fn = tn = 0
    for q in scored:
        escalated = q.top_score < t
        should_escalate = not q.answerable
        if should_escalate and escalated:
            tp += 1
        elif should_escalate and not escalated:
            fn += 1
        elif not should_escalate and escalated:
            fp += 1
        else:
            tn += 1

    unanswerable = tp + fn
    answerable = fp + tn
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / unanswerable if unanswerable else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return ThresholdPoint(
        t=t,
        tp=tp,
        fp=fp,
        fn=fn,
        tn=tn,
        precision=precision,
        recall=recall,
        f1=f1,
        hallucination_rate=fn / unanswerable if unanswerable else 0.0,
        over_escalation_rate=fp / answerable if answerable else 0.0,
    )


def choose_threshold(points: list[ThresholdPoint]) -> float:
    """Pick the threshold that maximises F1, favouring safety and the least aggressive tie.

    Among the F1-maximising thresholds, prefer the lowest hallucination rate, then the
    lowest over-escalation rate, then the lowest ``t`` — so when a plateau of thresholds
    scores identically we take the gentlest one that still earns the top F1.
    """
    if not points:
        raise ValueError("cannot choose a threshold from an empty sweep")
    best = max(
        points,
        key=lambda p: (p.f1, -p.hallucination_rate, -p.over_escalation_rate, -p.t),
    )
    return best.t


def evaluate_threshold(
    questions: list[GoldQuestion],
    retriever: Retriever,
    thresholds: tuple[float, ...] = THRESHOLDS,
) -> ThresholdReport:
    """Sweep ``thresholds`` over the gold set and choose the F1-optimal ``T``."""
    scored = top_scores(retriever, questions)
    points = [score_at(scored, t) for t in thresholds]
    return ThresholdReport(
        points=points,
        chosen_t=choose_threshold(points),
        answerable=sum(1 for q in scored if q.answerable),
        unanswerable=sum(1 for q in scored if not q.answerable),
    )


def format_report(report: ThresholdReport) -> str:
    """Render a :class:`ThresholdReport` as an aligned terminal table."""
    lines = [
        f"Escalation threshold sweep — {report.answerable} answerable / "
        f"{report.unanswerable} unanswerable (GAPS) questions.",
        "Escalation is the positive class; the score gate escalates when top score < T.",
        "",
        f"  {'T':>5}  {'Prec':>6}  {'Recall':>6}  {'F1':>6}  {'Halluc':>6}  {'OverEsc':>7}",
    ]
    for p in report.points:
        marker = " <- chosen" if p.t == report.chosen_t else ""
        lines.append(
            f"  {p.t:>5.2f}  {p.precision:>6.3f}  {p.recall:>6.3f}  {p.f1:>6.3f}  "
            f"{p.hallucination_rate:>6.3f}  {p.over_escalation_rate:>7.3f}{marker}"
        )
    chosen = next(p for p in report.points if p.t == report.chosen_t)
    lines += [
        "",
        f"Chosen T = {report.chosen_t:.2f}: escalation precision {chosen.precision:.3f}, "
        f"recall {chosen.recall:.3f}, F1 {chosen.f1:.3f}, "
        f"hallucination {chosen.hallucination_rate:.3f}, "
        f"over-escalation {chosen.over_escalation_rate:.3f}.",
    ]
    return "\n".join(lines)
