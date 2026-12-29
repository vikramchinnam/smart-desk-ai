# Generation eval (Ragas)

Retrieval eval (eval/BASELINE.md) measures whether the right documents are **found**;
this eval measures whether the final prose answer is **good** given what was found, per
spec §8.3. It runs the exact production answer path — the retained hybrid retriever, the
score gate, and the OpenAI answerer the agent actually uses — over every answerable gold
question, then scores the resulting `(question, answer, contexts, reference)` tuples with
[Ragas](https://docs.ragas.io).

## What it measures

| Metric | Meaning |
|---|---|
| **faithfulness** | is every claim in the answer supported by the retrieved context? — the quantitative counterpart to the "no hallucination" rubric, and the generation-side analogue of the threshold eval's hallucination rate |
| **answer_relevancy** | does the answer actually address the question asked? |
| **context_precision** | are the contexts that informed the answer on-topic (reference-aware) — i.e. is the context free of noise? |
| **context_recall** | does the retrieved context cover the reference answer? — the generation-side read on retrieval, complementing Hit@k/MRR |

Only questions the pipeline **answered** are scored: a refusal on an answerable question
has no prose to judge for faithfulness or relevance, and empty context breaks context
precision/recall. Refusals are counted and reported separately as a grounding-coverage
signal (at the retained T = 0.40 on the hybrid, the threshold eval reports a single
over-escalation — it-03 — so expect ~1 refusal here).

Unlike the retrieval and threshold evals, this one is **not deterministic or free**: Ragas
drives an LLM judge and makes network calls. The scoring backend therefore sits behind a
seam (`GenerationEvaluator` in `src/smartdesk/eval/generation.py`); the harness logic
(sample construction, aggregation, versioning, rendering) is pure and unit-tested with a
fake evaluator, and `ragas` is an optional extra so the core install stays light.

## Setup

| | |
|---|---|
| Retriever | `HybridRetriever` (dense + BM25, RRF) — the retained production tier (eval/BASELINE.md) |
| Answerer | `OpenAIAnswerer`, `gpt-4o-mini`, temperature 0 |
| Judge / embeddings | Ragas over `gpt-4o-mini` + `text-embedding-3-small` (OpenAI) |
| Index | persistent ChromaDB at `./.chroma`: **80 chunks across 23 documents** today (59 across 20 for the 2026-12-03 run) |
| Gold set | [`eval/gold_set.json`](gold_set.json) — the answerable questions are scored (45 today, 37 for the 2026-12-03 run; the 13 GAPS negatives are excluded) |
| Gate | k = 5, T = 0.40 (the production grounding gate) |

Reproduce:

```bash
pip install -e .[eval]     # ragas + langchain-openai (heavy; only needed for this eval)
smartdesk ingest           # build ./.chroma from kb/ (once)
smartdesk eval generation  # scores the hybrid tier and appends a run to generation_scores.json
```

Every run is stamped (retriever tier, models, gold path, date) and appended to
[`eval/generation_scores.json`](generation_scores.json), so scores are versioned and
comparable across retrieval configurations.

## Results — hybrid (final retrieval configuration)

Recorded 2026-12-03 on the retained hybrid retriever; **36 of 37 answerable questions
answered and scored, 1 refused** (it-03 — see below). Raw run in
[`generation_scores.json`](generation_scores.json).

| Metric | Score |
|---|---|
| faithfulness | **0.998** |
| answer_relevancy | 0.875 |
| context_precision | 0.863 |
| context_recall | 0.786 |

## Reading the result

- **faithfulness = 0.998** is the headline safety number, and it is essentially perfect: on
  this grounded, citation-constrained pipeline the answers almost never assert anything the
  retrieved context doesn't support. This is the generation-side confirmation of the
  "no hallucination" rubric — the complement to the threshold eval's 0.000 hallucination rate.
- **answer_relevancy = 0.875** — answers stay on the question; the gap from 1.0 is the
  expected cost of a concise help-desk tone that occasionally adds a neighbouring detail
  (e.g. the escalation contact alongside the asked-for step).
- **context_precision = 0.863 / context_recall = 0.786** read the retrieval through the
  generation lens. Recall is the lower number because several gold references are terse
  pointers ("…as described in the IT support FAQ") whose wording the retrieved chunk does
  not literally contain even when the right document is retrieved — the hybrid is already
  perfect on Hit@1/MRR@1 (eval/BASELINE.md), so this reflects reference phrasing, not a
  retrieval miss. It is the honest floor for a reference-aware metric on pointer-style gold.
- **The 1 refusal is it-03** ("How long is my account locked after too many failed sign-in
  attempts?"), whose top score (0.3885) sits just under T = 0.40 — the same single
  over-escalation the threshold eval records (eval/THRESHOLD.md). It is correctly excluded
  from the scored set rather than dragging the metrics down with an un-judgeable refusal.

### Caveats

- **Not deterministic.** Ragas uses an LLM judge, so re-running will move these numbers by a
  small margin. The run is versioned (not overwritten) precisely so drift is visible.
- **Transient judge errors.** A handful of judge calls hit `OpenAIConnectionError` during
  this run; Ragas drops those cells and the means are taken over the cells that returned, so
  a repeat may shift the third decimal. The counts above (36 scored / 1 refused) are exact.
- Re-run on another tier with `smartdesk eval generation --retriever {dense,sparse,rerank}`
  to compare; each run appends to the versioned log rather than overwriting it.

## Note 2026-12-20 — expanded knowledge base

The Ragas run above was recorded on the original 37 answerable questions and was not
re-run after three HR policies and eight gold questions were added (see the update in
eval/BASELINE.md). In a live answer-or-refuse check on the expanded set, 44 of 45
answerable questions were answered (the miss is it-03, as above) and all 13 unanswerable
questions were refused.

## Re-run 2026-12-23 — expanded knowledge base

Re-run on today's index (80 chunks across 23 documents) and gold set (45 answerable) with
`smartdesk eval generation`; **44 of 45 answered and scored, 1 refused** (it-03 again).
Appended to [`generation_scores.json`](generation_scores.json).

| Metric | 2026-12-03 (37 q) | **2026-12-23 (45 q)** |
|---|---|---|
| faithfulness | 0.998 | **0.998** |
| answer_relevancy | 0.875 | 0.786 |
| context_precision | 0.863 | 0.852 |
| context_recall | 0.786 | 0.818 |

**What changed:** faithfulness, the safety number, is unchanged at 0.998, and context recall
rose. Answer relevancy fell, so it was broken down per question (a separate
answer-relevancy-only pass over the same answers, mean 0.789):

- The original 37 questions average **0.82**; the eight new HR questions (hr-09 … hr-16)
  average **0.648**, so most of the drop comes from the new questions.
- The low end is dominated by a judge artifact, not a wrong answer. **hr-10** ("Can I work
  from home while I'm still on probation?") scores **0.000** for the answer "Employees still
  on probation work from the office every day, unless their manager agrees otherwise in
  writing. Therefore, you cannot work from home while on probation…", which is correct and
  direct; Ragas' answer relevancy scores an answer 0 when its judge reads it as
  non-committal, and the policy's own "unless…" clause appears to trigger that. The next
  lowest (it-05 0.448, it-07 0.564) are correct procedural answers whose steps go beyond
  the literal question.
- The judge also logged "returned 1 generations instead of requested 3" on a few samples:
  answer relevancy averages over three generated questions per answer, so those samples are
  noisier than usual. Between the two passes over the same day's answers, the mean moved
  0.786 → 0.789.

Reading: the answers stay grounded (faithfulness 0.998) and the drop in answer relevancy is
mostly measurement on the new HR questions, led by one zero on a correct answer. A
re-phrased reference or a stricter judge model would be the next step if this metric is to
carry weight; no change to the answer path is indicated.

## Re-run 2026-12-28 — unchanged within judge noise

Re-run on the same index (80 chunks across 23 documents) and gold set (45 answerable) with
`smartdesk eval generation`: **44 of 45 answered and scored, 1 refused** (it-03 again, the
known over-escalation). Appended to [`generation_scores.json`](generation_scores.json).

| Metric | 2026-12-03 (37 q) | 2026-12-23 (45 q) | **2026-12-28 (45 q)** |
|---|---|---|---|
| faithfulness | 0.998 | 0.998 | **0.993** |
| answer_relevancy | 0.875 | 0.786 | 0.781 |
| context_precision | 0.863 | 0.852 | 0.852 |
| context_recall | 0.786 | 0.818 | 0.818 |

**What changed:** nothing in the knowledge base, gold set, retrieval or answer path since
2026-12-23. Context precision and recall are identical, as expected: retrieval is
deterministic and unchanged (eval/BASELINE.md). Answer relevancy moved by 0.005, inside the
judge variance already noted above.

**Faithfulness 0.998 → 0.993** was checked rather than taken at face value: a
faithfulness-only pass over freshly generated answers the same day scored **1.000**, with no
answer below 1. Ragas judges faithfulness with an LLM, so one judge call scoring a claim as
unsupported is enough to cost about 0.007 on the mean of 44. That is judge variance, not an
unfaithful answer. The answers stay grounded, and no change to the answer path is indicated.
