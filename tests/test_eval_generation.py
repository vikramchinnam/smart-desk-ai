"""Behaviour of the generation eval: sample construction, aggregation, versioning, render.

Offline and deterministic — the Ragas scoring backend is a seam, so these tests inject a
fake evaluator and fake retriever/answerer and never touch the network or the real ``ragas``
dependency (the real :class:`RagasEvaluator` adapter is thin shape-mapping, exercised only
by the live ``smartdesk eval generation`` command).
"""

import json

from smartdesk.agent.answer import Answerer
from smartdesk.eval.generation import (
    METRICS,
    GenerationReport,
    GenerationSample,
    RunConfig,
    build_samples,
    evaluate_generation,
    format_report,
    record_run,
)
from smartdesk.models import ChunkMetadata, DocType, Domain, GoldQuestion, RetrievedChunk


def test_build_samples_covers_the_answerable_set_with_the_grounded_contexts() -> None:
    questions = [
        _q("it-01", "reset password", answerable=True, reference="Use the portal."),
        _q("neg-01", "where do I park", answerable=False),
    ]
    built = build_samples(questions, _Retriever(score=0.9), _EchoAnswerer(), min_score=0.4)

    # Only the answerable question becomes a sample; the negative is never scored.
    assert [s.id for s in built.samples] == ["it-01"]
    assert built.refused_ids == []
    sample = built.samples[0]
    assert sample.question == "reset password"
    assert sample.reference == "Use the portal."
    # Contexts are the exact chunk texts that cleared the score gate (what the answerer saw).
    assert sample.contexts == ["context for reset password"]
    assert "reset password" in sample.answer


def test_build_samples_records_refusals_instead_of_scoring_them() -> None:
    # A score below the gate means nothing is grounded, so the answerable question refuses.
    questions = [_q("it-01", "reset password", answerable=True, reference="x")]
    built = build_samples(questions, _Retriever(score=0.1), _EchoAnswerer(), min_score=0.4)

    assert built.samples == []
    assert built.refused_ids == ["it-01"]


def test_evaluate_generation_reports_means_scored_and_refused_counts() -> None:
    questions = [
        _q("a", "answerable one", answerable=True, reference="r"),
        _q("b", "answerable two", answerable=True, reference="r"),
        _q("c", "refused one", answerable=True, reference="r"),
    ]
    # "refused one" scores below the gate; the other two are answered and scored.
    retriever = _ByQuestionRetriever({"refused one": 0.1})
    scores = evaluate_generation(
        questions, retriever, _EchoAnswerer(), _FakeEvaluator(0.8), min_score=0.4
    )

    assert scores.scored == 2
    assert scores.refused == 1
    assert set(scores.scores) == set(METRICS)
    assert all(v == 0.8 for v in scores.scores.values())


def test_evaluate_generation_skips_the_backend_when_everything_refuses() -> None:
    questions = [_q("a", "q", answerable=True, reference="r")]
    evaluator = _FakeEvaluator(0.8)
    scores = evaluate_generation(
        questions, _Retriever(score=0.1), _EchoAnswerer(), evaluator, min_score=0.4
    )

    assert scores.scored == 0
    assert scores.refused == 1
    assert evaluator.calls == 0  # nothing to score, so the (costly) backend is not called
    assert scores.scores == {m: 0.0 for m in METRICS}


def test_record_run_appends_to_a_versioned_json_log(tmp_path) -> None:
    log = tmp_path / "generation_scores.json"
    first = _report(date="2026-12-03", faithfulness=0.90)
    second = _report(date="2026-12-04", faithfulness=0.95)

    record_run(first, log)
    record_run(second, log)

    history = json.loads(log.read_text(encoding="utf-8"))
    assert len(history) == 2  # newest appended, history preserved
    assert history[0]["config"]["date"] == "2026-12-03"
    assert history[1]["scores"]["scores"]["faithfulness"] == 0.95


def test_record_run_rejects_a_log_that_is_not_an_array(tmp_path) -> None:
    log = tmp_path / "generation_scores.json"
    log.write_text('{"not": "an array"}', encoding="utf-8")
    try:
        record_run(_report(), log)
    except ValueError as exc:
        assert "array" in str(exc)
    else:  # pragma: no cover - the call must raise
        raise AssertionError("expected a ValueError for a non-array log")


def test_format_report_lists_every_metric_and_the_config_line() -> None:
    report = _report(date="2026-12-03", faithfulness=0.912)
    report.scores.refused = 2

    text = format_report(report)
    assert "Generation eval (Ragas)" in text
    assert "hybrid" in text and "2026-12-03" in text
    assert "2 refused" in text
    for metric in METRICS:
        assert metric in text
    assert "0.912" in text


# --- helpers -------------------------------------------------------------------------


def _q(id_: str, question: str, *, answerable: bool, reference: str | None = None) -> GoldQuestion:
    return GoldQuestion(
        id=id_,
        question=question,
        category="IT",
        answerable=answerable,
        relevant_doc_ids=["doc"] if answerable else [],
        reference_answer=reference,
    )


def _chunk(text: str, score: float) -> RetrievedChunk:
    return RetrievedChunk(
        text=text,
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


class _Retriever:
    """Returns one chunk at a fixed score, echoing the question into the context text."""

    def __init__(self, score: float) -> None:
        self._score = score

    def retrieve(self, question: str, k: int = 5) -> list[RetrievedChunk]:
        return [_chunk(f"context for {question}", self._score)]


class _ByQuestionRetriever:
    """Like :class:`_Retriever` but with a per-question score override (default 0.9)."""

    def __init__(self, scores: dict[str, float]) -> None:
        self._scores = scores

    def retrieve(self, question: str, k: int = 5) -> list[RetrievedChunk]:
        return [_chunk(f"context for {question}", self._scores.get(question, 0.9))]


class _EchoAnswerer(Answerer):
    def generate(self, question: str, chunks: list[RetrievedChunk]) -> str:
        return f"Answer about {question}."


class _FakeEvaluator:
    """Returns a constant score for every metric and counts how often it is called."""

    def __init__(self, value: float) -> None:
        self._value = value
        self.calls = 0

    def evaluate(self, samples: list[GenerationSample]) -> dict[str, float]:
        self.calls += 1
        return {m: self._value for m in METRICS}


def _report(*, date: str = "2026-12-03", faithfulness: float = 0.9) -> GenerationReport:
    from smartdesk.eval.generation import GenerationScores

    return GenerationReport(
        config=RunConfig(
            retriever="hybrid",
            answer_model="gpt-4o-mini",
            embedding_model="text-embedding-3-small",
            gold_path="eval/gold_set.json",
            date=date,
            k=5,
            min_score=0.4,
        ),
        scores=GenerationScores(
            scores={m: faithfulness for m in METRICS}, scored=35, refused=0
        ),
    )
