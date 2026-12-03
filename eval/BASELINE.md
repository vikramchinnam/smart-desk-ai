# Retrieval baseline (the control)

These are the **dense-retrieval control numbers** for SmartDesk AI. Every later retrieval
change — the BM25 hybrid (T11) and the cross-encoder re-ranker (T12) — is measured against
them: an "improvement" only counts if it moves these numbers on the same gold set.

## Setup

| | |
|---|---|
| Retriever | `DenseRetriever` (dense top-k, cosine) |
| Embedding model | `text-embedding-3-small` (OpenAI) |
| Index | persistent ChromaDB at `./.chroma`, 59 chunks across 20 documents |
| Gold set | [`eval/gold_set.json`](gold_set.json) — 50 questions (37 answerable, 13 unanswerable) |
| Metric scope | the 37 answerable questions; the 13 unanswerable negatives are scored by the threshold eval (T6), not here |
| Date recorded | 2026-12-02 |

Reproduce:

```bash
smartdesk ingest          # build ./.chroma from kb/ (once)
smartdesk eval retrieval   # prints the table below
```

## Results — Hit@k / MRR@k

### Overall (n=37)

| k | Hit@k | MRR@k |
|---|-------|-------|
| 1 | 0.973 | 0.973 |
| 3 | 1.000 | 0.982 |
| 5 | 1.000 | 0.982 |
| 10 | 1.000 | 0.982 |

### Per category

| Category | n | Hit@1 | MRR@1 | Hit@3 | MRR@3 | Hit@5 | MRR@5 | Hit@10 | MRR@10 |
|----------|---|-------|-------|-------|-------|-------|-------|--------|--------|
| HR | 8 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| IT | 14 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| Onboarding | 7 | 0.857 | 0.857 | 1.000 | 0.905 | 1.000 | 0.905 | 1.000 | 0.905 |
| Payroll | 8 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |

## Reading the control

- The one sub-perfect cell is **Onboarding Hit@1 = 0.857** (6/7): a single question whose
  correct document is not ranked first but is recovered by k=3. This is the headroom a
  hybrid or re-ranker has to beat — the categories already at 1.000 cannot improve, so
  overall gains will come from Onboarding and from MRR@1.
- Everything is answered within the top 3 documents (Hit@3 = 1.000 overall), so the dense
  baseline is already strong on this corpus; improvements must be judged on **MRR@1** and
  the Onboarding Hit@1, not on recall at larger k.

## Retrieval ladder (§6.2 increments)

Each increment is scored on the **same gold set and index** as the control above, so the
only variable is the retriever. Reproduce any rung with `smartdesk eval retrieval
--retriever {dense,sparse,hybrid}`.

- **Increment 1 — +BM25 (T11).** In-house Okapi BM25 (`retrieval/sparse.py`), fused with
  dense by Reciprocal Rank Fusion (`retrieval/hybrid.py`). BM25 influences only the
  *order*; each chunk keeps its dense cosine as its score, so the escalation gate's
  absolute-confidence signal is preserved (see hybrid.py).
- Increment 2 — +cross-encoder re-ranker (T12) — not yet landed.

### Overall (n=37) — only the cells that move

Everything already sits at 1.000 for Hit@3 and above, so the whole ladder is decided at
rank 1. Date recorded: 2026-12-03 (`text-embedding-3-small`, 59 chunks / 20 docs).

| Tier | Hit@1 | MRR@1 | MRR@3 | Onboarding Hit@1 | IT Hit@1 |
|------|-------|-------|-------|------------------|----------|
| Dense (control) | 0.973 | 0.973 | 0.982 | 0.857 | 1.000 |
| Sparse (BM25) | 0.973 | 0.973 | 0.986 | **1.000** | 0.929 |
| **Hybrid (dense+BM25, RRF)** | **1.000** | **1.000** | **1.000** | **1.000** | **1.000** |

### Δ vs the dense control and the retention decision

- **Sparse alone is a wash.** BM25 recovers the one Onboarding miss (Hit@1 0.857 → 1.000)
  but introduces a new IT miss (1.000 → 0.929) where a lexical near-match outranks the
  semantically correct chunk. Net overall Hit@1 is unchanged (0.973); MRR@3 nudges up
  (+0.004). Not worth shipping on its own.
- **Hybrid earns its place — RETAINED.** Fusing the two rankings takes the best of each:
  it keeps the Onboarding recovery *and* repairs the sparse IT regression, lifting every
  category to a perfect **Hit@1 = MRR@1 = 1.000** (overall Hit@1 +0.027, MRR@1 +0.027,
  MRR@3 +0.018 vs dense). It strictly dominates both the dense control and sparse with no
  regression anywhere, so the hybrid is now the production retriever (`wiring.py`).
- **Threshold unchanged.** Re-fitting T on the hybrid tier (`smartdesk eval threshold
  --retriever hybrid`, eval/THRESHOLD.md) lands on the same **T = 0.40** at the same
  operating point (precision 0.929, recall 1.000, F1 0.963, hallucination 0.000), so no
  gate change was needed — the hybrid only reorders results while preserving the dense
  cosine the gate reads.
- **Caveat.** This corpus is small (20 docs) and the baseline was already near-perfect, so
  the absolute headroom was one Onboarding question. The hybrid closes it cleanly and costs
  nothing on escalation; the re-ranker (T12) now has no retrieval-eval headroom left and
  should be judged on MRR and on generation quality (T13) instead.
