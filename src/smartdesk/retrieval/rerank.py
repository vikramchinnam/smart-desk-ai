"""Cross-encoder re-ranking: the second retrieval increment (docs/spec.md §6.2, T12).

Dense and sparse retrieval both score a chunk *in isolation* — the query and the chunk are
embedded (or term-counted) separately and compared. A **cross-encoder** instead scores the
(query, chunk) *pair jointly*, so it can weigh how directly a chunk answers this particular
question rather than how similar the two texts look overall. Applied as a re-ranker, it
re-orders a small candidate pool that a cheaper first-stage retriever (here the RRF hybrid)
has already narrowed down — the standard retrieve-then-rerank cascade.

:class:`LexicalReranker` is a deterministic, dependency-free stand-in for a neural
cross-encoder (e.g. ``bge-reranker-base``), mirroring the rationale behind the hand-rolled
BM25 (:mod:`~smartdesk.retrieval.sparse`) and the :class:`~smartdesk.ingestion.embed.
HashingEmbedder`: the corpus is tiny, and keeping the re-ranker in-process makes the ladder
reproducible and unit-testable offline with no model download. It scores a pair by how much
of the query's content the chunk covers — a joint query→chunk signal the first-stage scores
do not capture. A neural cross-encoder would slot in behind the same :class:`Reranker` seam.

**The score a chunk carries out is still its first-stage (dense cosine) score, not the
re-ranker score** — exactly as :mod:`~smartdesk.retrieval.hybrid` keeps the dense cosine.
The re-ranker, like BM25, influences only the *order*; its relevance score is uncalibrated
and not comparable across queries, so folding it into the escalation gate's absolute-
confidence threshold ``T`` (eval/THRESHOLD.md) would break the answerable/unanswerable
separation the gate depends on. Re-ranking reorders results while preserving the dense
cosine the gate reads, so ``T`` is re-fit on this tier only insofar as reordering changes
which chunk is top-1.
"""

from __future__ import annotations

import re
from typing import Protocol, runtime_checkable

from smartdesk.models import RetrievedChunk

_TOKEN = re.compile(r"[a-z0-9]+")

# Mirrors the stop-word list in sparse.py / embed.py: ubiquitous function words carry no
# relevance signal, so a pair should not look more relevant for sharing "the"/"is"/"to".
_STOP_WORDS = frozenset(
    "a an and are as at be by do does for from how i in is it my of on or that the to "
    "was what when where which who will with you your can could should would me".split()
)

# Candidate depth the re-ranker reconsiders from the first-stage retriever before trimming
# to k. Comfortably exceeds this corpus so every chunk a question could want reaches the
# re-ranker; a real cross-encoder is the expensive stage, so in production this bounds its
# cost. The first-stage order breaks ties, so a larger pool never reorders a confident top.
_CANDIDATE_POOL = 50


def _tokenize(text: str) -> list[str]:
    """Lowercase alphanumeric tokens with stop words removed (cf. sparse.py)."""
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP_WORDS]


class Retriever(Protocol):
    """The first-stage retrieval seam the cascade re-orders (dense / sparse / hybrid)."""

    def retrieve(self, question: str, k: int = ...) -> list[RetrievedChunk]: ...


@runtime_checkable
class Reranker(Protocol):
    """Scores each (question, chunk-text) pair jointly for relevance; higher is better.

    The seam a neural cross-encoder would also satisfy. Scores are only comparable *within*
    one call's list — they rank a single question's candidates, nothing more.
    """

    def score(self, question: str, texts: list[str]) -> list[float]: ...


class LexicalReranker:
    """Deterministic, offline cross-encoder stand-in: score a pair by query coverage.

    For each candidate, the score is the fraction of the query's distinct content tokens that
    appear in the chunk. Unlike the first-stage scores this is a *joint* query→chunk signal,
    so it can promote a chunk that answers the whole question over one that merely looks
    similar. An empty query scores every candidate 0.0, leaving the first-stage order intact.
    """

    def score(self, question: str, texts: list[str]) -> list[float]:
        query = set(_tokenize(question))
        if not query:
            return [0.0] * len(texts)
        return [len(query & set(_tokenize(text))) / len(query) for text in texts]


class RerankRetriever:
    """Re-order a first-stage retriever's candidate pool with a :class:`Reranker`.

    The first-stage retriever (the RRF hybrid in production) supplies a candidate pool; the
    re-ranker re-scores each candidate against the question; the pool is re-ordered by that
    score with the first-stage rank breaking ties, and the top ``k`` returned. Each chunk
    keeps the **score it arrived with** (the dense cosine the hybrid carries), so the
    escalation gate still reads a calibrated confidence; only ``rank`` is reassigned.
    """

    def __init__(
        self,
        base: Retriever,
        reranker: Reranker,
        *,
        candidate_pool: int = _CANDIDATE_POOL,
    ) -> None:
        # ``base`` is any first-stage Retriever (dense/sparse/hybrid), named via a Protocol
        # rather than a concrete class — the same seam hybrid.py uses for its sub-retrievers.
        self._base = base
        self._reranker = reranker
        self._candidate_pool = candidate_pool

    def retrieve(self, question: str, k: int = 5) -> list[RetrievedChunk]:
        """Return up to ``k`` chunks re-ordered by the re-ranker, scored by the first stage."""
        depth = max(k, self._candidate_pool)
        candidates = self._base.retrieve(question, k=depth)
        scores = self._reranker.score(question, [c.text for c in candidates])
        # Sort by re-ranker score desc, breaking ties by the first-stage rank (ascending) so
        # a confident first-stage ordering is preserved when the re-ranker cannot separate.
        order = sorted(range(len(candidates)), key=lambda i: (-scores[i], candidates[i].rank))
        return [
            candidates[i].model_copy(update={"rank": rank})
            for rank, i in enumerate(order[:k], start=1)
        ]
