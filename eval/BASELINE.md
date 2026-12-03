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
