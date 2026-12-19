# `hybrid.py`

## Responsibility

Hybrid retrieval — fuse the dense and sparse rankings (spec §6.2, T11 increment 1). The
**retained production retriever** (`wiring.py`): on the gold set it strictly dominates both
the dense control and sparse alone, reaching perfect Hit@1/MRR@1 across every category (see
`eval/BASELINE.md`).

## Public interface (the seam)

- `HybridRetriever(dense, sparse, *, candidate_pool=100, rrf_c=60)`
- `retrieve(question, k=5) -> list[RetrievedChunk]` — ordered by Reciprocal Rank Fusion;
  each chunk's `score` is its **dense cosine** (not the RRF score), `rank` is the fused rank,
  and `dense_rank` / `sparse_rank` say where it ranked under each retriever alone (None if
  absent). The live trace uses these to show what BM25 changed.
- `mode = "hybrid"` (the dense and sparse retrievers say `"dense"` / `"bm25"`).

## Why it's shaped this way

Fusion is **RRF**: `fused = Σ 1/(rrf_c + rank)` over the two rankings — it needs only ranks,
so it is robust to combining a bounded cosine with an unbounded BM25 score.

The subtlety is the reported **score**. In SmartDesk the retrieved score doubles as the
escalation gate's *absolute* confidence (threshold `T`, eval/THRESHOLD.md). An RRF score
(≈0.016–0.033) carries no calibrated meaning — a top-ranked off-topic chunk scores the same
as a top-ranked on-topic one — so folding it into the gate would collapse the
answerable/unanswerable separation. The hybrid therefore lets BM25 influence only the
*order* (what the retrieval eval measures) while each chunk keeps its **dense cosine** as its
score. `T` is unchanged at 0.40: re-fitting on the hybrid confirms the same operating point.

Chunks are keyed across the two rankings by their text (unique per chunk; `doc_id` alone
collides). `candidate_pool` is pulled from each retriever before fusing so every candidate
carries a dense cosine; a chunk beyond the dense depth falls back to a `0.0` confidence.

## How to use

```bash
smartdesk eval retrieval --retriever hybrid
smartdesk eval threshold --retriever hybrid    # re-fit T on the retained tier
```

```python
from smartdesk.retrieval.hybrid import HybridRetriever
from smartdesk.retrieval.sparse import SparseRetriever
retriever = HybridRetriever(dense, SparseRetriever(index.all_chunks()))
```

## How it's verified

[`tests/test_retrieval_hybrid.py`](../../../tests/test_retrieval_hybrid.md) — fusion
surfaces the relevant chunk, the reported score is the dense cosine (not the RRF score) and
stays in `[0, 1]`, and protocol conformance.
