"""Hybrid retrieval: fuse dense and sparse rankings (docs/spec.md §6.2, increment 1).

A hybrid combines the dense retriever's semantic recall with BM25's exact-term precision.
Fusion here is **Reciprocal Rank Fusion (RRF)**: each chunk's fused score is the sum over
the two rankings of ``1 / (c + rank)``, so a chunk ranked highly by *either* retriever
surfaces, and one ranked highly by *both* surfaces strongest. RRF needs only ranks — no
per-retriever score scale to calibrate — which is what makes it robust to fusing a bounded
cosine with an unbounded BM25 score.

**The score a chunk carries out is its dense cosine similarity, not the RRF score.** That is
deliberate. In SmartDesk the retrieved score is not just a ranking artefact: the grounding
gate and the threshold sweep (eval/THRESHOLD.md) read the top chunk's score as an *absolute*
confidence and escalate below ``T``. An RRF score (≈0.016–0.033) carries no such calibrated
meaning — a top-ranked off-topic chunk scores the same as a top-ranked on-topic one — so
folding it into that gate would collapse the answerable/unanswerable separation escalation
depends on. By letting BM25 influence only the *order* (what the retrieval eval measures)
while the *confidence* stays the dense cosine, the hybrid can be swapped in without
destabilising escalation; ``T`` shifts only insofar as fusion changes which chunk is top-1.
"""

from __future__ import annotations

from typing import Protocol

from smartdesk.models import RetrievedChunk

# RRF's rank-smoothing constant (Cormack et al., 2009). Large relative to the handful of
# ranks that matter, so it damps the difference between adjacent top ranks and stops any one
# retriever's #1 from dominating the fusion outright.
_RRF_C = 60

# Candidate depth pulled from each retriever before fusing. Comfortably exceeds this corpus
# so every chunk a question could want is seen by both retrievers (and therefore carries a
# dense cosine); only a chunk beyond the dense depth falls back to a 0.0 confidence.
_CANDIDATE_POOL = 100


class Retriever(Protocol):
    """The retrieval seam both sub-retrievers satisfy (dense.py / sparse.py)."""

    def retrieve(self, question: str, k: int = ...) -> list[RetrievedChunk]: ...


class HybridRetriever:
    """Fuse a dense and a sparse retriever by RRF, reporting the dense cosine as score."""

    mode = "hybrid"

    def __init__(
        self,
        dense: Retriever,
        sparse: Retriever,
        *,
        candidate_pool: int = _CANDIDATE_POOL,
        rrf_c: int = _RRF_C,
    ) -> None:
        self._dense = dense
        self._sparse = sparse
        self._candidate_pool = candidate_pool
        self._rrf_c = rrf_c

    def retrieve(self, question: str, k: int = 5) -> list[RetrievedChunk]:
        """Return up to ``k`` chunks ranked by RRF, each scored by its dense cosine."""
        depth = max(k, self._candidate_pool)
        dense_hits = self._dense.retrieve(question, k=depth)
        sparse_hits = self._sparse.retrieve(question, k=depth)

        fused: dict[str, float] = {}
        chunks: dict[str, RetrievedChunk] = {}
        for hits in (dense_hits, sparse_hits):
            for chunk in hits:
                key = _key(chunk)
                fused[key] = fused.get(key, 0.0) + 1.0 / (self._rrf_c + chunk.rank)
                chunks.setdefault(key, chunk)
        dense_score = {_key(chunk): chunk.score for chunk in dense_hits}
        # Each chunk's rank under either retriever alone: provenance for the live trace.
        dense_rank = {_key(chunk): chunk.rank for chunk in dense_hits}
        sparse_rank = {_key(chunk): chunk.rank for chunk in sparse_hits}

        ranked = sorted(fused, key=lambda key: fused[key], reverse=True)
        return [
            chunks[key].model_copy(
                update={
                    "score": dense_score.get(key, 0.0),
                    "rank": rank,
                    "dense_rank": dense_rank.get(key),
                    "sparse_rank": sparse_rank.get(key),
                }
            )
            for rank, key in enumerate(ranked[:k], start=1)
        ]


def _key(chunk: RetrievedChunk) -> str:
    """A chunk has no id, but its text is unique within the corpus, so it keys a chunk
    across the two rankings — ``doc_id`` alone would collide (a document contributes
    several chunks)."""
    return chunk.text
