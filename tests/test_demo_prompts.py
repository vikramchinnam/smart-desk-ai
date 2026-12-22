"""The console's demo prompts: the bundled file is valid, and the check scores claims right.

Offline: the bundled prompts are validated against the real knowledge base's doc_ids, and
the check runs over a fake mode-switching retriever and a fake classifier, so each rule
(best-of-k gate, top document, thin margin, route) is pinned without a network call. The
live run against the real index is ``smartdesk eval demo-prompts``.
"""

from pathlib import Path

import pytest

from smartdesk.agent.intents import Intent
from smartdesk.eval.demo_prompts import (
    check_demo_prompts,
    check_routes,
    format_report,
    format_routes,
)
from smartdesk.ingestion.parse import parse_kb
from smartdesk.models import ChunkMetadata, DocType, Domain, RetrievedChunk
from smartdesk.retrieval.switch import SearchMode
from smartdesk.ui.demo_prompts import (
    DemoGroup,
    DemoPrompt,
    DemoPromptsError,
    Expectation,
    load_demo_prompts,
)

_KB = Path("kb")


# -- the bundled file ---------------------------------------------------------------------


@pytest.fixture(scope="module")
def groups() -> list[DemoGroup]:
    return load_demo_prompts()


def test_bundled_prompts_load_with_several_groups(groups: list[DemoGroup]) -> None:
    assert len(groups) >= 4
    assert all(group.prompts for group in groups)


def test_every_expected_document_exists_in_the_knowledge_base(groups: list[DemoGroup]) -> None:
    known = {doc.doc_id for doc in parse_kb(_KB)}
    named = {exp.doc for g in groups for p in g.prompts for exp in p.expect.values() if exp.doc}
    assert named, "expected at least one top-document claim"
    assert not named - known, f"demo prompts name unknown doc_ids: {sorted(named - known)}"


def test_every_prompt_that_switches_mode_makes_a_checkable_claim(
    groups: list[DemoGroup],
) -> None:
    # A prompt picked to show off a search mode must say what that mode does, or the live
    # check could never catch it going stale.
    unchecked = [p.text for g in groups for p in g.prompts if p.mode and not p.expect]
    assert not unchecked


def test_prompt_texts_are_unique(groups: list[DemoGroup]) -> None:
    texts = [p.text for g in groups for p in g.prompts]
    assert len(texts) == len(set(texts))


def test_load_raises_on_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(DemoPromptsError):
        load_demo_prompts(tmp_path / "nope.json")


def test_load_raises_on_an_unknown_search_mode(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text(
        '{"groups": [{"title": "t", "blurb": "b", "prompts": '
        '[{"text": "x", "mode": "sparse", "intent": "answer", "note": "n"}]}]}',
        encoding="utf-8",
    )
    with pytest.raises(DemoPromptsError):
        load_demo_prompts(bad)


# -- the check ----------------------------------------------------------------------------


def _hit(doc_id: str, score: float, rank: int) -> RetrievedChunk:
    meta = ChunkMetadata(
        doc_id=doc_id, title=doc_id, domain=Domain.IT, doc_type=DocType.PROCEDURE, source="s"
    )
    return RetrievedChunk(text=f"{doc_id}-{rank}", metadata=meta, score=score, rank=rank)


class _ByMode:
    """A mode-switching retriever with a fixed ranking per mode."""

    def __init__(self, rankings: dict[str, list[RetrievedChunk]]) -> None:
        self._rankings, self._mode = rankings, "hybrid"

    def use(self, mode: SearchMode) -> None:
        self._mode = mode

    def retrieve(self, question: str, k: int = 5) -> list[RetrievedChunk]:
        return self._rankings[self._mode][:k]


def _group(**expect: Expectation) -> list[DemoGroup]:
    prompt = DemoPrompt(text="q", intent=Intent.ANSWER, note="n", expect=expect)
    return [DemoGroup(title="g", blurb="b", prompts=[prompt])]


def test_a_lower_ranked_passage_above_the_cut_off_counts_as_answered() -> None:
    # Hybrid ranks an off-topic document first, but a passage further down clears the gate,
    # so SmartDesk still answers: exactly what retrieve_grounded does.
    retriever = _ByMode({"hybrid": [_hit("conduct", 0.19, 1), _hit("mfa", 0.54, 2)]})
    checks = check_demo_prompts(_group(hybrid=Expectation(answered=True, doc="conduct")), retriever)
    assert checks[0].passed and checks[0].best_score == 0.54 and checks[0].top_doc == "conduct"


def test_a_refusal_claim_fails_when_any_passage_clears_the_cut_off() -> None:
    retriever = _ByMode({"bm25": [_hit("faq", 0.30, 1), _hit("policy", 0.45, 2)]})
    checks = check_demo_prompts(_group(bm25=Expectation(answered=False)), retriever)
    assert not checks[0].passed


def test_a_wrong_top_document_fails_even_when_answered() -> None:
    retriever = _ByMode({"dense": [_hit("handbook", 0.72, 1), _hit("day-one", 0.60, 2)]})
    checks = check_demo_prompts(_group(dense=Expectation(answered=True, doc="day-one")), retriever)
    assert not checks[0].passed


def test_a_claim_close_to_the_cut_off_is_flagged_thin() -> None:
    retriever = _ByMode({"dense": [_hit("wfh", 0.415, 1)], "hybrid": [_hit("wfh", 0.55, 1)]})
    checks = check_demo_prompts(
        _group(dense=Expectation(answered=True), hybrid=Expectation(answered=True)), retriever
    )
    by_mode = {c.mode: c for c in checks}
    assert by_mode["dense"].passed and by_mode["dense"].thin
    assert by_mode["hybrid"].passed and not by_mode["hybrid"].thin


def test_format_report_marks_failures_thin_claims_and_totals() -> None:
    retriever = _ByMode({"dense": [_hit("wfh", 0.415, 1)], "bm25": [_hit("x", 0.6, 1)]})
    checks = check_demo_prompts(
        _group(dense=Expectation(answered=True), bm25=Expectation(answered=False)), retriever
    )
    report = format_report(checks)
    assert "ok (thin)" in report and "FAIL" in report
    assert "1/2 claims hold" in report and "1 FAILED" in report


class _Classifier:
    def __init__(self, intent: Intent) -> None:
        self._intent = intent

    def classify(self, message: str, history: list[tuple[str, str]]) -> Intent:
        assert history == []  # each prompt is checked as the first message of a session
        return self._intent


def test_routes_are_checked_as_the_first_message_of_a_session() -> None:
    ok = check_routes(_group(), _Classifier(Intent.ANSWER))
    wrong = check_routes(_group(), _Classifier(Intent.ESCALATE))
    assert ok[0].passed and not wrong[0].passed
    assert "1 FAILED" in format_routes(wrong)
