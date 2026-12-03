"""The committed gold set satisfies T5's acceptance criteria and matches the real KB.

These guard the measuring instrument itself: enough questions, enough unanswerable
negatives, unique ids, and — crucially — every document-level label points at a doc_id
that actually exists in the knowledge base, so a hit can never be impossible to score.
"""

from pathlib import Path

import pytest

from smartdesk.eval.gold import GoldSetError, answerable, load_gold_set
from smartdesk.ingestion.parse import parse_kb

_GOLD = Path("eval/gold_set.json")
_KB = Path("kb")


@pytest.fixture(scope="module")
def questions() -> list:
    return load_gold_set(_GOLD)


def test_gold_set_has_at_least_forty_questions(questions: list) -> None:
    assert len(questions) >= 40


def test_gold_set_has_ten_to_fifteen_unanswerable_negatives(questions: list) -> None:
    negatives = [q for q in questions if not q.answerable]
    assert 10 <= len(negatives) <= 15
    # A negative must carry no relevant docs, or it would wrongly be scored.
    assert all(q.relevant_doc_ids == [] for q in negatives)


def test_question_ids_are_unique(questions: list) -> None:
    ids = [q.id for q in questions]
    assert len(ids) == len(set(ids))


def test_every_answerable_question_has_doc_level_labels(questions: list) -> None:
    assert answerable(questions), "expected answerable questions with relevant_doc_ids"
    for q in answerable(questions):
        assert q.relevant_doc_ids


def test_both_domains_are_covered(questions: list) -> None:
    categories = {q.category for q in questions}
    assert "IT" in categories
    assert "HR" in categories


def test_every_relevant_doc_id_exists_in_the_knowledge_base(questions: list) -> None:
    known = {doc.doc_id for doc in parse_kb(_KB)}
    labelled = {doc_id for q in questions for doc_id in q.relevant_doc_ids}
    missing = labelled - known
    assert not missing, f"gold set references unknown doc_ids: {sorted(missing)}"


def test_load_gold_set_raises_on_missing_file(tmp_path: Path) -> None:
    with pytest.raises(GoldSetError):
        load_gold_set(tmp_path / "nope.json")


def test_load_gold_set_raises_on_malformed_entry(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text('[{"id": "x"}]', encoding="utf-8")  # missing required fields
    with pytest.raises(GoldSetError):
        load_gold_set(bad)
