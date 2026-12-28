"""The eval write-ups quote the knowledge base and gold set the evals were last run on.

``eval/BASELINE.md``, ``eval/THRESHOLD.md``, ``eval/GENERATION.md`` and the README each state
"today's" chunk, document and question counts. Those numbers are evidence: they say which
knowledge base the recorded metrics belong to. If ``kb/`` or ``eval/gold_set.json`` changes
and the evals are not re-run, the write-ups silently describe a corpus that no longer exists.

These tests recount from the real ``kb/`` (parse + chunk, offline: no embeddings, no network)
and the real gold set, and fail when any quoted count disagrees. The fix is never to edit
the number alone: re-ingest, re-run the three evals, then update the docs (see
``tests/test_eval_doc_counts.md``).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from smartdesk.eval.gold import load_gold_set
from smartdesk.ingestion.chunk import chunk_doc
from smartdesk.ingestion.parse import parse_kb

_ROOT = Path(__file__).resolve().parent.parent

_RERUN = (
    "the knowledge base or gold set changed since the evals were recorded: re-ingest, re-run "
    "`smartdesk eval retrieval`, `eval threshold` and `eval generation`, then update the "
    "counts, results and 'latest re-run' date in the eval docs and README"
)


@pytest.fixture(scope="module")
def live() -> dict[str, int]:
    """Today's counts, from the committed kb/ and gold set."""
    docs = parse_kb(_ROOT / "kb")
    questions = load_gold_set(_ROOT / "eval" / "gold_set.json")
    answerable = sum(1 for q in questions if q.answerable)
    return {
        "documents": len(docs),
        "chunks": sum(len(chunk_doc(d)) for d in docs),
        "questions": len(questions),
        "answerable": answerable,
        "unanswerable": len(questions) - answerable,
    }


# (file, phrase pattern with named groups). Each pattern matches the "today" figure only,
# never the historical first-record figure that sits beside it.
_CLAIMS: list[tuple[str, str]] = [
    (
        "eval/BASELINE.md",
        r"\*\*(?P<chunks>\d+) chunks across (?P<documents>\d+) documents\*\* today",
    ),
    (
        "eval/BASELINE.md",
        r"\*\*(?P<questions>\d+) questions \((?P<answerable>\d+) answerable, "
        r"(?P<unanswerable>\d+) unanswerable\)\*\* today",
    ),
    (
        "eval/THRESHOLD.md",
        r"\*\*(?P<chunks>\d+) chunks across (?P<documents>\d+) documents\*\* today",
    ),
    (
        "eval/THRESHOLD.md",
        r"\*\*(?P<questions>\d+) questions \((?P<answerable>\d+) answerable, "
        r"(?P<unanswerable>\d+) unanswerable\)\*\* today",
    ),
    (
        "eval/GENERATION.md",
        r"\*\*(?P<chunks>\d+) chunks across (?P<documents>\d+) documents\*\* today",
    ),
    (
        "eval/GENERATION.md",
        r"the answerable questions are scored \((?P<answerable>\d+) today",
    ),
    (
        "README.md",
        r"\((?P<documents>\d+) documents, (?P<chunks>\d+) chunks once ingested\)",
    ),
    (
        "README.md",
        r"(?P<questions>\d+) questions, (?P<answerable>\d+) answerable plus\s+"
        r"(?P<unanswerable>\d+)\s+deliberately unanswerable",
    ),
]


def _claim_id(path: str, pattern: str) -> str:
    """``eval/BASELINE.md:chunks+documents`` — which file and which counts a case checks."""
    names = re.findall(r"\?P<(\w+)>", pattern)
    return f"{path}:{'+'.join(names)}"


@pytest.mark.parametrize(
    ("path", "pattern"), _CLAIMS, ids=[_claim_id(path, pattern) for path, pattern in _CLAIMS]
)
def test_quoted_counts_match_live_kb_and_gold_set(
    path: str, pattern: str, live: dict[str, int]
) -> None:
    text = (_ROOT / path).read_text(encoding="utf-8")
    matches = list(re.finditer(pattern, text))
    # Exactly one: if the phrase is reworded, the guard must fail loudly rather than pass
    # by matching nothing.
    assert len(matches) == 1, (
        f"{path}: expected exactly one count phrase matching {pattern!r}, found "
        f"{len(matches)}; if you reworded it, update _CLAIMS in this test"
    )
    quoted = {name: int(value) for name, value in matches[0].groupdict().items()}
    actual = {name: live[name] for name in quoted}
    assert quoted == actual, f"{path} quotes {quoted}, but today it is {actual}: {_RERUN}"
