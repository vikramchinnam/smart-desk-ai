"""Generation evaluation: answer quality on the answerable gold set, scored with Ragas.

Retrieval eval (§8.1) measures whether the right documents are *found*; this eval measures
whether the final prose answer is *good* given what was found. It runs the exact production
answer path — the same retriever, score gate, and answerer the agent uses — over every
answerable gold question, then scores the resulting (question, answer, contexts, reference)
tuples with Ragas (docs/spec.md §8.3):

* **faithfulness** — is every claim in the answer supported by the retrieved context? (the
  quantitative counterpart to the "no hallucination" rubric; the generation-side analogue
  of the threshold eval's hallucination rate).
* **answer_relevancy** — does the answer actually address the question?
* **context_precision** — are the retrieved contexts that informed the answer on-topic
  (reference-aware), i.e. is the context free of noise?
* **context_recall** — does the retrieved context cover the reference answer? (the
  generation-side read on retrieval, complementing Hit@k/MRR).

Ragas needs an LLM and embeddings and makes network calls, so — exactly like
:class:`~smartdesk.agent.answer.OpenAIAnswerer` — the scoring backend sits behind a seam
(:class:`GenerationEvaluator`). This module's own logic (sample construction, aggregation,
versioned recording, rendering) is pure and deterministic, and is unit-tested with a fake
evaluator; the real :class:`RagasEvaluator` is a thin, lazily-imported adapter.

Only questions that the pipeline actually *answered* are scored: a refusal on an answerable
question has no prose to judge for faithfulness or relevance, and empty context breaks
context precision/recall. Refusals are counted and reported separately as a grounding-
coverage signal rather than silently dropped.

**Versioning.** Each run is stamped with the retrieval tier, answer/embedding models, gold
path, and date, then appended to ``eval/generation_scores.json`` so scores are reproducible
and comparable across retrieval configurations (acceptance: "re-run against the final
retrieval configuration" — the hybrid; see eval/BASELINE.md).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

from smartdesk.agent.answer import (
    DEFAULT_K,
    DEFAULT_MIN_SCORE,
    Answerer,
    Retriever,
    answer_from_grounded,
    retrieve_grounded,
)
from smartdesk.eval.gold import answerable
from smartdesk.models import GoldQuestion

# The Ragas metrics this eval reports, in display order. Kept here (not hard-coded in the
# renderer) so the fake evaluator in tests and the real adapter agree on the metric set.
METRICS: tuple[str, ...] = (
    "faithfulness",
    "answer_relevancy",
    "context_precision",
    "context_recall",
)


class GenerationSample(BaseModel):
    """One answered gold question reduced to the four fields Ragas scores.

    ``contexts`` is the exact grounded context the answerer saw (post score gate), so
    faithfulness and context precision/recall measure the real generation, not an idealised
    retrieval.
    """

    id: str
    question: str
    answer: str
    contexts: list[str]
    reference: str | None = None


class GenerationSamples(BaseModel):
    """The built samples plus the ids that were refused (answerable but not answered)."""

    samples: list[GenerationSample]
    refused_ids: list[str] = Field(default_factory=list)


class GenerationScores(BaseModel):
    """Mean Ragas metric scores over the scored samples, with coverage counts."""

    scores: dict[str, float]
    scored: int
    refused: int


class RunConfig(BaseModel):
    """What produced a set of scores — the fingerprint that makes a run reproducible."""

    retriever: str
    answer_model: str
    embedding_model: str
    gold_path: str
    date: str
    k: int
    min_score: float


class GenerationReport(BaseModel):
    """A full generation-eval run: its config fingerprint and the scores it produced."""

    config: RunConfig
    scores: GenerationScores


class GenerationEvaluator(Protocol):
    """The Ragas seam: score answered samples, returning a mean per metric in :data:`METRICS`.

    Satisfied by :class:`RagasEvaluator` in production and by a fake in tests.
    """

    def evaluate(self, samples: list[GenerationSample]) -> dict[str, float]: ...


def build_samples(
    questions: list[GoldQuestion],
    retriever: Retriever,
    answerer: Answerer,
    *,
    k: int = DEFAULT_K,
    min_score: float = DEFAULT_MIN_SCORE,
) -> GenerationSamples:
    """Run the production answer path over the answerable gold set into Ragas samples.

    Each answerable question is retrieved and gated exactly as the live agent does
    (:func:`~smartdesk.agent.answer.retrieve_grounded` +
    :func:`~smartdesk.agent.answer.answer_from_grounded`), so the scored answer is the one
    the system would really give. Questions the pipeline refuses carry no judgeable answer
    and are returned as ``refused_ids`` instead of samples.
    """
    samples: list[GenerationSample] = []
    refused_ids: list[str] = []
    for q in answerable(questions):
        grounded = retrieve_grounded(q.question, retriever, k=k, min_score=min_score)
        result = answer_from_grounded(q.question, grounded, answerer)
        if not result.answered:
            refused_ids.append(q.id)
            continue
        samples.append(
            GenerationSample(
                id=q.id,
                question=q.question,
                answer=result.answer,
                contexts=[c.text for c in grounded],
                reference=q.reference_answer,
            )
        )
    return GenerationSamples(samples=samples, refused_ids=refused_ids)


def evaluate_generation(
    questions: list[GoldQuestion],
    retriever: Retriever,
    answerer: Answerer,
    evaluator: GenerationEvaluator,
    *,
    k: int = DEFAULT_K,
    min_score: float = DEFAULT_MIN_SCORE,
) -> GenerationScores:
    """Build samples from the answerable set and score them with ``evaluator``.

    With no answered samples (every answerable question refused), every metric is 0.0 and
    the evaluator is not called — there is nothing to score.
    """
    built = build_samples(questions, retriever, answerer, k=k, min_score=min_score)
    refused = len(built.refused_ids)
    if not built.samples:
        return GenerationScores(scores={m: 0.0 for m in METRICS}, scored=0, refused=refused)
    raw = evaluator.evaluate(built.samples)
    scores = {m: float(raw[m]) for m in METRICS if m in raw}
    return GenerationScores(scores=scores, scored=len(built.samples), refused=refused)


def record_run(report: GenerationReport, path: Path | str) -> None:
    """Append ``report`` to the versioned JSON log at ``path`` (newest last).

    The log is a JSON array of runs. A missing or empty file starts a fresh array; a
    malformed one is a hard error rather than silently discarding history.
    """
    file = Path(path)
    history: list[dict[str, object]] = []
    if file.exists() and file.read_text(encoding="utf-8").strip():
        loaded = json.loads(file.read_text(encoding="utf-8"))
        if not isinstance(loaded, list):
            raise ValueError(f"{file}: expected a JSON array of runs, got {type(loaded).__name__}")
        history = loaded
    history.append(report.model_dump())
    file.write_text(json.dumps(history, indent=2) + "\n", encoding="utf-8")


def format_report(report: GenerationReport) -> str:
    """Render a :class:`GenerationReport` as an aligned terminal block."""
    cfg = report.config
    scores = report.scores
    lines = [
        f"Generation eval (Ragas) — {scores.scored} answered of "
        f"{scores.scored + scores.refused} answerable questions scored"
        + (f", {scores.refused} refused" if scores.refused else "")
        + ".",
        f"Retriever: {cfg.retriever}  ·  answer model: {cfg.answer_model}  ·  "
        f"embeddings: {cfg.embedding_model}  ·  {cfg.date}",
        "",
        f"  {'metric':<18}  {'score':>6}",
    ]
    for metric in METRICS:
        if metric in scores.scores:
            lines.append(f"  {metric:<18}  {scores.scores[metric]:>6.3f}")
    return "\n".join(lines)


class RagasEvaluator:
    """Production evaluator backed by Ragas, driven by OpenAI models.

    Thin and lazily imported (``ragas`` is an optional extra; ``pip install -e .[eval]``):
    it maps samples to a Ragas evaluation dataset, runs the four §8.3 metrics with an OpenAI
    LLM and embeddings, and returns the mean per metric. All judging happens in Ragas; this
    class only adapts shapes, so the testable logic stays in the pure functions above.
    """

    def __init__(
        self,
        api_key: str,
        answer_model: str = "gpt-4o-mini",
        embedding_model: str = "text-embedding-3-small",
    ) -> None:
        self._api_key = api_key
        self._answer_model = answer_model
        self._embedding_model = embedding_model

    def evaluate(self, samples: list[GenerationSample]) -> dict[str, float]:
        from langchain_openai import ChatOpenAI, OpenAIEmbeddings
        from ragas import EvaluationDataset, evaluate
        from ragas.dataset_schema import EvaluationResult
        from ragas.metrics import (
            answer_relevancy,
            context_precision,
            context_recall,
            faithfulness,
        )

        dataset = EvaluationDataset.from_list(
            [
                {
                    "user_input": s.question,
                    "response": s.answer,
                    "retrieved_contexts": s.contexts,
                    "reference": s.reference or "",
                }
                for s in samples
            ]
        )
        result = evaluate(
            dataset=dataset,
            metrics=[faithfulness, answer_relevancy, context_precision, context_recall],
            llm=ChatOpenAI(model=self._answer_model, openai_api_key=self._api_key, temperature=0),
            embeddings=OpenAIEmbeddings(
                model=self._embedding_model, openai_api_key=self._api_key
            ),
        )
        assert isinstance(result, EvaluationResult)  # synchronous evaluate returns a result
        # Ragas keys answer relevancy as "answer_relevancy"; normalise to :data:`METRICS`.
        # A judge call that errored leaves a NaN cell; mean(skipna) ignores it, so the score
        # is the mean over the cells that returned (reported as a caveat in eval/GENERATION.md).
        raw = result.to_pandas().mean(numeric_only=True).to_dict()
        return {m: float(raw[m]) for m in METRICS if m in raw}
