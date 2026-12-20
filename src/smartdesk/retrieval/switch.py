"""Switchable retrieval: pick the search mode per turn (dense, BM25, hybrid or compare).

The console lets an Employee choose how SmartDesk searches the knowledge base, to see what
each retriever contributes:

- ``dense`` — semantic search alone.
- ``bm25`` — keyword search alone. Results are **ranked** by BM25 but **scored** by their
  dense cosine, because a BM25 score is unbounded (see :mod:`smartdesk.retrieval.sparse`)
  and the grounding gate reads the score as a 0–1 confidence. So "I don't know" means the
  same thing in every mode.
- ``hybrid`` — dense and BM25 fused by RRF (the production default).
- ``compare`` — answers from the hybrid, and also runs dense alone so the trace can show
  how the two rankings differ (:attr:`SwitchableRetriever.compared`).

One instance belongs to one conversation, which runs one turn at a time, so switching the
mode never affects another session.
"""

from __future__ import annotations

from typing import Literal, Protocol, get_args

from smartdesk.models import RetrievedChunk

SearchMode = Literal["dense", "bm25", "hybrid", "compare"]
SEARCH_MODES: tuple[str, ...] = get_args(SearchMode)

# How deep to look up dense cosines for BM25's results: the whole corpus in practice, so a
# BM25 hit scores 0.0 only if dense similarity would not rank it at all.
_DENSE_DEPTH = 100


class _Retriever(Protocol):
    def retrieve(self, question: str, k: int = ...) -> list[RetrievedChunk]: ...


class SwitchableRetriever:
    """Route each search to the retriever for the current mode (see the module docstring)."""

    def __init__(
        self,
        dense: _Retriever,
        sparse: _Retriever,
        hybrid: _Retriever,
        *,
        mode: SearchMode = "hybrid",
    ) -> None:
        self._dense, self._sparse, self._hybrid = dense, sparse, hybrid
        self.mode: SearchMode = mode
        self.use(mode)
        self.compared: list[RetrievedChunk] | None = None
        """Dense alone's top results from the last search, set only in ``compare`` mode."""

    def use(self, mode: SearchMode) -> None:
        """Search in ``mode`` from the next call on.

        Raises:
            ValueError: if ``mode`` is not one of :data:`SEARCH_MODES`.
        """
        if mode not in SEARCH_MODES:
            raise ValueError(f"Unknown search mode {mode!r}; choose one of {SEARCH_MODES}.")
        self.mode = mode

    def retrieve(self, question: str, k: int = 5) -> list[RetrievedChunk]:
        """The top ``k`` chunks for ``question`` in the current mode."""
        self.compared = None
        if self.mode == "dense":
            return self._dense.retrieve(question, k=k)
        if self.mode == "bm25":
            return self._keywords_only(question, k)
        results = self._hybrid.retrieve(question, k=k)
        if self.mode == "compare":
            self.compared = self._dense.retrieve(question, k=k)
        return results

    def _keywords_only(self, question: str, k: int) -> list[RetrievedChunk]:
        """BM25's ranking, each chunk scored by its dense cosine (0.0 if dense missed it)."""
        dense = {c.text: c for c in self._dense.retrieve(question, k=max(k, _DENSE_DEPTH))}
        out = []
        for chunk in self._sparse.retrieve(question, k=k):
            match = dense.get(chunk.text)
            out.append(
                chunk.model_copy(
                    update={
                        "score": match.score if match else 0.0,
                        "dense_rank": match.rank if match else None,
                        "sparse_rank": chunk.rank,
                    }
                )
            )
        return out
