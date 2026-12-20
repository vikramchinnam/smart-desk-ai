"""Behaviour of the switchable retriever: one search mode per turn, chosen by the client.

Offline: the dense, sparse and hybrid sides are fakes that return fixed rankings, so each
mode's routing, scoring and comparison are checked without an index or a network call.
"""

import pytest

from smartdesk.models import ChunkMetadata, DocType, Domain, RetrievedChunk
from smartdesk.retrieval.switch import SEARCH_MODES, SwitchableRetriever


def _hit(doc_id: str, rank: int, score: float) -> RetrievedChunk:
    meta = ChunkMetadata(
        doc_id=doc_id,
        title=doc_id,
        domain=Domain.IT,
        doc_type=DocType.PROCEDURE,
        section="s",
        source=f"{doc_id}.md",
    )
    return RetrievedChunk(text=f"text of {doc_id}", metadata=meta, score=score, rank=rank)


class _Fixed:
    """A retriever that returns a fixed ranking (cut to k) and counts its calls."""

    def __init__(self, mode: str, *hits: RetrievedChunk) -> None:
        self.mode, self._hits, self.calls = mode, list(hits), 0

    def retrieve(self, question: str, k: int = 5) -> list[RetrievedChunk]:
        self.calls += 1
        return self._hits[:k]


def _switch(mode: str = "hybrid") -> tuple[SwitchableRetriever, _Fixed, _Fixed, _Fixed]:
    dense = _Fixed("dense", _hit("a", 1, 0.8), _hit("b", 2, 0.6), _hit("c", 3, 0.3))
    sparse = _Fixed("bm25", _hit("c", 1, 9.5), _hit("a", 2, 4.0), _hit("z", 3, 1.0))
    hybrid = _Fixed("hybrid", _hit("a", 1, 0.8), _hit("c", 2, 0.3))
    return SwitchableRetriever(dense, sparse, hybrid, mode=mode), dense, sparse, hybrid  # type: ignore[arg-type]


def test_the_four_modes_are_dense_bm25_hybrid_and_compare() -> None:
    assert SEARCH_MODES == ("dense", "bm25", "hybrid", "compare")


def test_dense_and_hybrid_modes_use_that_retriever_alone() -> None:
    switch, dense, sparse, hybrid = _switch()
    switch.use("dense")
    assert [c.metadata.doc_id for c in switch.retrieve("q", k=2)] == ["a", "b"]
    switch.use("hybrid")
    assert [c.metadata.doc_id for c in switch.retrieve("q", k=2)] == ["a", "c"]
    assert sparse.calls == 0 and switch.compared is None


def test_bm25_mode_ranks_by_keywords_but_scores_by_dense_similarity() -> None:
    switch, *_ = _switch("bm25")
    results = switch.retrieve("q", k=3)

    # The order is BM25's; the score is each chunk's dense cosine, so the 0.40 cut-off still
    # means the same thing. A chunk dense never ranked scores 0.0.
    assert [(c.metadata.doc_id, c.rank, c.score) for c in results] == [
        ("c", 1, 0.3),
        ("a", 2, 0.8),
        ("z", 3, 0.0),
    ]
    assert [(c.sparse_rank, c.dense_rank) for c in results] == [(1, 3), (2, 1), (3, None)]


def test_compare_mode_answers_from_the_hybrid_and_keeps_the_dense_list_for_the_trace() -> None:
    switch, *_ = _switch("compare")
    results = switch.retrieve("q", k=2)

    assert [c.metadata.doc_id for c in results] == ["a", "c"]  # what the answer uses
    assert switch.compared is not None
    assert [c.metadata.doc_id for c in switch.compared] == ["a", "b"]  # dense alone, top k

    switch.use("hybrid")
    switch.retrieve("q", k=2)
    assert switch.compared is None  # only a compare turn carries a comparison


def test_mode_reports_the_current_choice_and_an_unknown_mode_is_rejected() -> None:
    switch, *_ = _switch()
    assert switch.mode == "hybrid"
    switch.use("bm25")
    assert switch.mode == "bm25"
    with pytest.raises(ValueError, match="sparse"):
        switch.use("sparse")  # type: ignore[arg-type]
