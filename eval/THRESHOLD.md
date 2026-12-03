# Escalation threshold (tuning T)

This is where the escalation threshold **T** is chosen from evidence, per spec §7.1/§8.2.
The grounding gate (`smartdesk.agent.answer`) escalates when the top retrieval score is
**below T** _or_ the LLM self-assesses the context as insufficient. Here we tune the score
half: sweep T over the gold set and read the escalation curve.

## What the sweep measures

The confidence signal is the **top-1 retrieval score** — the score gate answers a question
iff at least one retrieved chunk clears T (`score >= T`), so a question is *escalated* at T
exactly when its top score is `< T`. Escalation is the positive class, scored against the
gold labels (answerable → should answer; the 13 deliberate GAPS negatives → should escalate):

| Metric | Meaning |
|---|---|
| Escalation precision | of what we escalated, the fraction that truly needed it |
| Escalation recall | of what should escalate, the fraction we caught |
| F1 | harmonic mean of the two — the number T is chosen to maximise |
| **Hallucination rate** | unanswerable questions answered anyway (`1 − recall`) — the safety metric |
| Over-escalation rate | answerable questions needlessly refused |

Only the deterministic score gate is swept; the LLM self-assessment gate is a runtime
second line applied *below* T, so the score-gate hallucination rate is an **upper bound**
on the combined system's. The sweep needs no model calls and is fully reproducible.

## Setup

| | |
|---|---|
| Retriever | `DenseRetriever` (dense top-k, cosine) — the T5 baseline |
| Embedding model | `text-embedding-3-small` (OpenAI) |
| Index | persistent ChromaDB at `./.chroma`, 59 chunks across 20 documents |
| Gold set | [`eval/gold_set.json`](gold_set.json) — 50 questions (37 answerable, 13 unanswerable) |
| Grid | T = 0.00 → 0.60, step 0.02 |
| Date recorded | 2026-12-03 |

Reproduce:

```bash
smartdesk ingest             # build ./.chroma from kb/ (once)
smartdesk eval threshold     # prints the sweep below and the chosen T
```

## Results — the escalation curve (key rows)

| T | Prec | Recall | F1 | Halluc | OverEsc |
|------|------|--------|------|--------|---------|
| ≤ 0.26 | 0.000 | 0.000 | 0.000 | 1.000 | 0.000 |
| 0.30 | 1.000 | 0.385 | 0.556 | 0.615 | 0.000 |
| 0.34 | 1.000 | 0.692 | 0.818 | 0.308 | 0.000 |
| 0.38 | 1.000 | 0.846 | 0.917 | 0.154 | 0.000 |
| **0.40** | **0.929** | **1.000** | **0.963** | **0.000** | **0.027** |
| 0.46 | 0.929 | 1.000 | 0.963 | 0.000 | 0.027 |
| 0.48 | 0.867 | 1.000 | 0.929 | 0.000 | 0.054 |
| 0.60 | 0.684 | 1.000 | 0.813 | 0.000 | 0.162 |

## Chosen T = 0.40

**F1 peaks at 0.963 on the plateau T ∈ [0.40, 0.46]; 0.40 is the gentlest value on it.**
The two score distributions nearly separate — answerable top scores run 0.39–0.91, the
GAPS negatives 0.26–0.40 — so there is a clean knee:

- **Below 0.40** the negatives start leaking through the score gate: at 0.38 the
  hallucination rate is already 0.154 and it climbs to 0.615 by 0.30. Every negative in
  this corpus tops out at ≤ 0.3986, so **0.40 is the lowest T that escalates all of them**
  (recall 1.000, hallucination 0.000).
- **Above 0.46** nothing is gained on recall (already 1.000) and over-escalation only
  grows — 0.054 at 0.48, 0.162 at 0.60 — as genuinely answerable questions get refused.
- The single over-escalation at T = 0.40 is **it-03** ("How long is my account locked
  after too many failed sign-in attempts?", top score 0.3885), which scores just under the
  strongest negative. Refusing it and offering a ticket is the safe failure here, and the
  LLM gate cannot rescue a question the score gate has already dropped — accepting one
  over-escalation to hold hallucination at zero is the right trade for a help desk.

T is a per-tier quantity: **re-run this sweep and re-fit T** when the BM25 hybrid (T11) and
the cross-encoder re-ranker (T12) change the score distribution.

## Re-fit on the hybrid tier (T11) — T unchanged at 0.40

The hybrid (dense + BM25, RRF — now the production retriever, see eval/BASELINE.md) is the
retained tier, so T is re-fit on it: `smartdesk eval threshold --retriever hybrid`. The
sweep chooses the **same T = 0.40** at the **same operating point** (precision 0.929, recall
1.000, F1 0.963, hallucination 0.000, over-escalation 0.027). This is expected: the hybrid
reports each chunk's dense cosine as its score and only reorders results, so the top-1
confidence distribution the gate thresholds on is essentially the dense one. The curve
*below* the knee is gentler (e.g. recall 0.923 at T=0.38 vs the dense 0.846) because fusion
promotes the right chunk on a few questions, but the chosen knee and its safety guarantee
are identical. No gate change was needed.

## Re-fit on the re-ranker tier (T12) — T unchanged at 0.40

The cross-encoder re-ranker (`retrieval/rerank.py`) was also re-fit for completeness, even
though it is **not retained** (it regresses the hybrid on the retrieval eval — see
eval/BASELINE.md): `smartdesk eval threshold --retriever rerank`. The sweep again chooses the
**same T = 0.40** at the **same operating point** (precision 0.929, recall 1.000, F1 0.963,
hallucination 0.000, over-escalation 0.027). This is expected for the same reason as the
hybrid: the re-ranker carries each chunk's dense cosine and only reorders, so the top-1
confidence the gate reads is unchanged at the knee. So escalation would be unaffected either
way — the decision to drop the re-ranker rests entirely on the retrieval ladder, not on T.
