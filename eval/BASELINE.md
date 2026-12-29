# Retrieval baseline (the control)

These are the **dense-retrieval control numbers** for SmartDesk AI. Every later retrieval
change — the BM25 hybrid (T11) and the cross-encoder re-ranker (T12) — is measured against
them: an "improvement" only counts if it moves these numbers on the same gold set.

## Setup

| | |
|---|---|
| Retriever | `DenseRetriever` (dense top-k, cosine) |
| Embedding model | `text-embedding-3-small` (OpenAI) |
| Index | persistent ChromaDB at `./.chroma`: **80 chunks across 23 documents** today (59 chunks across 20 documents when the control was first recorded) |
| Gold set | [`eval/gold_set.json`](gold_set.json) — **58 questions (45 answerable, 13 unanswerable)** today (50: 37 + 13 at first record) |
| Metric scope | the answerable questions; the 13 unanswerable negatives are scored by the threshold eval (T6), not here |
| Date recorded | 2026-12-02; **latest re-run 2026-12-28** (see the last section) |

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
- **Increment 2 — +cross-encoder re-ranker (T12).** A retrieve-then-rerank cascade
  (`retrieval/rerank.py`): the hybrid supplies a candidate pool, the re-ranker re-scores
  each (question, chunk) pair jointly and re-orders. The re-ranker is `LexicalReranker`, a
  dependency-free, offline cross-encoder stand-in (query-coverage scoring) — same in-house
  rationale as the hand-rolled BM25. Like BM25 it influences only the *order*; each chunk
  keeps its dense cosine, so T is unaffected except insofar as the reorder changes top-1.

### Overall (n=37) — only the cells that move

The dense/sparse/hybrid rungs are all 1.000 at Hit@3 and above, so those are decided at
rank 1 — but the re-ranker pushes one question *below* rank 3, so Hit@3 now moves too and is
shown. Date recorded: 2026-12-03 (`text-embedding-3-small`, 59 chunks / 20 docs).

| Tier | Hit@1 | MRR@1 | Hit@3 | MRR@3 | Onboarding Hit@1 | IT Hit@1 |
|------|-------|-------|-------|-------|------------------|----------|
| Dense (control) | 0.973 | 0.973 | 1.000 | 0.982 | 0.857 | 1.000 |
| Sparse (BM25) | 0.973 | 0.973 | 1.000 | 0.986 | **1.000** | 0.929 |
| **Hybrid (dense+BM25, RRF)** | **1.000** | **1.000** | **1.000** | **1.000** | **1.000** | **1.000** |
| Hybrid + re-ranker | 0.973 | 0.973 | _0.973_ | 0.978 | 0.857 | 1.000 |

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
- **Re-ranker regresses the hybrid — NOT RETAINED.** With the hybrid already perfect, the
  re-ranker had zero headroom to gain and only risk to add, and the measurement bears that
  out: it is strictly *worse* than the hybrid everywhere it differs (overall Hit@1 1.000 →
  0.973, MRR@1 1.000 → 0.973, MRR@3 1.000 → 0.978) and it uniquely drops **Hit@3 to 0.973** —
  below even the dense control's 1.000. The cause is the one Onboarding question: the hybrid
  ranks its relevant doc #1, but a crude lexical re-rank promotes a different chunk with
  higher literal query-term overlap, pushing the correct doc past rank 3 (recovered only at
  k=5). This is the classic failure mode of a weak re-ranker discarding a strong first-stage
  order. Per the evidence-over-defaults principle, **the re-ranker is dropped; the hybrid
  stays the production retriever.** Reporting the negative result *is* the result.
- **Threshold unchanged on both landed tiers.** Re-fitting T on the hybrid (`smartdesk eval
  threshold --retriever hybrid`) and on the re-ranker (`--retriever rerank`) both land on the
  same **T = 0.40** at the same operating point (precision 0.929, recall 1.000, F1 0.963,
  hallucination 0.000, over-escalation 0.027; eval/THRESHOLD.md). Expected: every tier reports
  the dense cosine as its score and only reorders, so the top-1 confidence the gate reads is
  essentially the dense one. No gate change was needed at any rung.
- **Caveat.** This corpus is small (20 docs) and the dense baseline was already near-perfect,
  so the absolute headroom was a single Onboarding question. The hybrid closes it cleanly and
  costs nothing on escalation. The re-ranker has no retrieval-eval headroom left to win and a
  measured downside here; a neural cross-encoder behind the same seam might recover the lost
  question, but on this corpus the honest call is to keep the hybrid and judge any re-ranker
  on generation quality (T13), not on a saturated retrieval metric.

## Update 2026-12-20 — expanded knowledge base

Three HR policies were added (`hr-wfh-policy`, `hr-reimbursement-policy`,
`hr-performance-review`; the index is now **80 chunks across 23 documents**) with eight new
answerable gold questions (hr-09 … hr-16; the gold set is now 58: 45 answerable, 13
unanswerable). Re-run on the same commands:

| Retriever | n | Hit@1 | Hit@3 | MRR@10 |
|---|---|---|---|---|
| dense (control) | 45 | 0.978 | 1.000 | 0.985 |
| hybrid (retained) | 45 | **1.000** | 1.000 | **1.000** |

The hybrid stays perfect across all four categories, including the eight new HR questions,
and still dominates the dense control (its one miss is the same Onboarding question as
before). The retention decision is unchanged. The re-ranker was not re-run; it is not
wired in.

## Re-run 2026-12-23 — all four tiers on today's knowledge base

Re-run of every rung on the current index (80 chunks across 23 documents, checked against
`kb/`: no source file is newer than the index) and gold set (45 answerable, 13 unanswerable),
with `smartdesk eval retrieval --retriever {dense,sparse,hybrid,rerank}`:

| Tier | n | Hit@1 | MRR@1 | Hit@3 | MRR@3 | MRR@10 | Onboarding Hit@1 | IT Hit@1 | HR Hit@1 |
|------|---|-------|-------|-------|-------|--------|------------------|----------|----------|
| Dense (control) | 45 | 0.978 | 0.978 | 1.000 | 0.985 | 0.985 | 0.857 | 1.000 | 1.000 |
| Sparse (BM25) | 45 | 0.956 | 0.956 | 1.000 | 0.978 | 0.978 | **1.000** | 0.929 | 0.938 |
| **Hybrid (dense+BM25, RRF)** | 45 | **1.000** | **1.000** | **1.000** | **1.000** | **1.000** | **1.000** | **1.000** | **1.000** |
| Hybrid + re-ranker | 45 | 0.978 | 0.978 | _0.978_ | 0.978 | 0.981 | 0.857 | 1.000 | 1.000 |

**What changed since the first record:** the knowledge base grew by three HR policies
(work from home, expense reimbursement, performance review) and the gold set by eight HR
questions. The shape of the ladder is the same: the hybrid is still perfect in every
category and strictly dominates the dense control; sparse alone still trades the Onboarding
recovery for IT misses, and now also one new HR miss (HR Hit@1 0.938); the re-ranker still
pushes the same Onboarding question past rank 3 (recovered at k=10). The retention decision
stands: **hybrid in production, re-ranker not retained.**

## Re-run 2026-12-28 — all four tiers, unchanged

Re-run of every rung on the same index (80 chunks across 23 documents) and gold set (45
answerable questions scored), with `smartdesk eval retrieval --retriever
{dense,sparse,hybrid,rerank}`. **Every figure matches the 2026-12-23 table exactly:**

| Tier | n | Hit@1 | MRR@1 | Hit@3 | MRR@3 | MRR@10 | Onboarding Hit@1 | IT Hit@1 | HR Hit@1 |
|------|---|-------|-------|-------|-------|--------|------------------|----------|----------|
| Dense (control) | 45 | 0.978 | 0.978 | 1.000 | 0.985 | 0.985 | 0.857 | 1.000 | 1.000 |
| Sparse (BM25) | 45 | 0.956 | 0.956 | 1.000 | 0.978 | 0.978 | **1.000** | 0.929 | 0.938 |
| **Hybrid (dense+BM25, RRF)** | 45 | **1.000** | **1.000** | **1.000** | **1.000** | **1.000** | **1.000** | **1.000** | **1.000** |
| Hybrid + re-ranker | 45 | 0.978 | 0.978 | _0.978_ | 0.978 | 0.981 | 0.857 | 1.000 | 1.000 |

**What changed since 2026-12-23:** nothing in the knowledge base, the gold set or the
retrieval code (later commits touched only OpenAI timeouts and session handling), and the
numbers confirm it. Payroll is 1.000 on every tier. The retention decision stands:
**hybrid in production, re-ranker not retained.**
