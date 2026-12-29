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
| Index | persistent ChromaDB at `./.chroma`: **80 chunks across 23 documents** today (59 across 20 when T was first fitted) |
| Gold set | [`eval/gold_set.json`](gold_set.json) — **58 questions (45 answerable, 13 unanswerable)** today (50: 37 + 13 at first fit) |
| Grid | T = 0.00 → 0.60, step 0.02 |
| Date recorded | 2026-12-03; **latest re-run 2026-12-28** (see the last section) |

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

## Update 2026-12-20 — expanded knowledge base: T kept at 0.40

After three HR policies were added (work from home, expense reimbursement, performance
review; 80 chunks across 23 documents) and the gold set grew to 45 answerable + 13
unanswerable, the hybrid sweep (`smartdesk eval threshold --retriever hybrid`) reads:

| T | Prec | Recall | F1 | Halluc | OverEsc |
|---|---|---|---|---|---|
| 0.40 (in use) | 0.909 | 0.769 | 0.833 | 0.231 | 0.022 |
| 0.50 (sweep's F1 pick) | 0.812 | 1.000 | 0.897 | 0.000 | 0.067 |

**The score gate alone no longer escalates every gap question at 0.40.** Three negatives
now sit near the new documents: neg-08 (international per-diem, 0.46, nearest
`hr-reimbursement-policy`), neg-09 (relocating to another office, 0.49, nearest
`hr-wfh-policy`) and neg-11 (gym timings, 0.43, nearest `hr-wfh-policy`). The second gate
catches them: the answer model replies with the insufficient-context sentence because the
passages do not answer the question, so **all 13 negatives are still refused end to end**
(checked with the live pipeline), and the 8 bare gap topics ("parking", "gym", …) are too.

**Why T stays at 0.40.** Raising it to 0.50 would refuse three answerable questions
instead of one: it-03 (0.388, already the known over-escalation), it-07 (lost
authenticator phone, 0.464) and hr-16 (performance rating scale, 0.500). It would also put
short topic messages such as "tax declaration" (0.50) on the edge. The two-gate design
exists for exactly this case; the cost is that escalation of these three questions now
depends on the model gate rather than on the score gate.

## Re-run 2026-12-23 — T stays at 0.40, both gates re-checked

Re-run on today's index (80 chunks across 23 documents) and gold set (45 answerable, 13
unanswerable): `smartdesk eval threshold --retriever hybrid` reproduces the 2026-12-20 sweep
exactly, and the dense tier was swept alongside for comparison:

| Tier | T | Prec | Recall | F1 | Halluc (score gate) | OverEsc |
|---|---|---|---|---|---|---|
| Hybrid (production) | **0.40 (in use)** | 0.909 | 0.769 | 0.833 | 0.231 | 0.022 |
| Hybrid | 0.50 (sweep's F1 pick) | 0.812 | 1.000 | 0.897 | 0.000 | 0.067 |
| Dense | 0.40 | 0.909 | 0.769 | 0.833 | 0.231 | 0.022 |
| Dense | 0.50 (sweep's F1 pick) | 0.867 | 1.000 | 0.929 | 0.000 | 0.044 |

**End to end, all 13 negatives are still refused** (checked today through the live answer
path, hybrid, T = 0.40): ten by the score gate (top scores 0.239–0.373) and three by the
model gate, the same three as on 2026-12-20, near the new HR documents: neg-08 international
per-diem (top 0.464), neg-09 relocating to another office (0.490) and neg-11 gym timings
(0.432). On the answerable side, the generation run of the same day answered 44 of 45 (the
miss is it-03, the known over-escalation; eval/GENERATION.md).

**What changed since the first fit:** on the original 20 documents the score gate alone
escalated every negative at 0.40 (hallucination 0.000). The three new HR policies lift three
negatives above 0.40, so the score gate's upper bound on hallucination is now 0.231 and the
model gate does the rest. Keeping T = 0.40 refuses one answerable question; moving to 0.50
would refuse three (it-03, it-07, hr-16) to make the score gate alone safe again. The
decision recorded on 2026-12-20 stands: **T = 0.40, with the two-gate design**, and the
combined system's measured hallucination rate on the negatives is 0/13.

## Re-run 2026-12-28 — T stays at 0.40, both gates re-checked again

Re-run on the same index (80 chunks across 23 documents) and gold set (45 answerable, 13
unanswerable). Both sweeps reproduce the 2026-12-23 figures exactly:

| Tier | T | Prec | Recall | F1 | Halluc (score gate) | OverEsc |
|---|---|---|---|---|---|---|
| Hybrid (production) | **0.40 (in use)** | 0.909 | 0.769 | 0.833 | 0.231 | 0.022 |
| Hybrid | 0.44 | 0.917 | 0.846 | 0.880 | 0.154 | 0.022 |
| Hybrid | 0.48 | 0.857 | 0.923 | 0.889 | 0.077 | 0.044 |
| Hybrid | 0.50 (sweep's F1 pick) | 0.812 | 1.000 | 0.897 | 0.000 | 0.067 |
| Dense | 0.40 | 0.909 | 0.769 | 0.833 | 0.231 | 0.022 |
| Dense | 0.50 (sweep's F1 pick) | 0.867 | 1.000 | 0.929 | 0.000 | 0.044 |

**End to end, all 13 negatives are refused** (re-checked today through the live answer
path: hybrid, k = 5, T = 0.40, `gpt-4o-mini`). Ten are refused by the score gate, with top
scores 0.222–0.373, and three by the model gate:

| Negative | Top score | Nearest document | Refused by |
|---|---|---|---|
| neg-11 gym timings | 0.432 | hr-wfh-policy | model gate |
| neg-08 international per-diem | 0.464 | hr-reimbursement-policy | model gate |
| neg-09 relocating to another office | 0.490 | hr-wfh-policy | model gate |

The lowest-scoring answerable questions sit in the same band: it-03 0.388 (the known
over-escalation, refused at 0.40), it-07 0.464 and hr-16 0.500. Raising T to 0.50 would
refuse those two as well, tripling over-escalation (1 → 3 of 45), for no gain end to end.

**Corrections to the 2026-12-23 section:** the lowest score-gate negative is 0.222 (neg-04),
not 0.239, and neg-11's top score is 0.432 (fixed above). Neither changes a conclusion.

**Decision: T = 0.40 with the two-gate design**, unchanged. Measured hallucination on the
negatives is 0/13 end to end. The score gate alone would let 3 of 13 through at 0.40, so the
model gate is load-bearing for the three questions nearest the new HR policies. Discussed
in issue #62.
