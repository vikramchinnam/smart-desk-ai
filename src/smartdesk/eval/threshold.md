# `threshold.py`

## Responsibility

Threshold evaluation — sweep the escalation threshold **T** over the gold set and tune it
from the escalation curve (spec §7.1/§8.2). This is how the score half of the grounding
gate's "grounded or escalate" is justified by numbers rather than guessed.

## Public interface (the seam)

- `evaluate_threshold(questions, retriever, thresholds=THRESHOLDS) -> ThresholdReport`
- `format_report(report) -> str` — aligned terminal table + the chosen-T summary line.
- `top_scores(retriever, questions) -> list[ScoredQuestion]` — the one-retrieval-per-question
  step that reduces each question to its label and top-1 score.
- `score_at(scored, t) -> ThresholdPoint` — the confusion matrix + metrics at one T.
- `choose_threshold(points) -> float` — the selection rule.
- `ThresholdReport` / `ThresholdPoint` / `ScoredQuestion` — the result shapes; `Retriever`
  — the scored seam (satisfied by `DenseRetriever`).

## Why it's shaped this way

The confidence signal is the **top-1 retrieval score**: the score gate answers a question
iff a chunk clears T (`score >= T`), so a question is *escalated* at T exactly when its top
score is `< T` — the same decision `answer_question` makes. Escalation is the positive
class, scored against the gold labels (answerable → should answer; the 13 GAPS negatives →
should escalate):

- **precision** `TP/(TP+FP)`, **recall** `TP/(TP+FN)`, **F1** their harmonic mean.
- **hallucination rate** `FN/unanswerable` (`1 − recall`) — the safety metric.
- **over-escalation rate** `FP/answerable` — answerable questions needlessly refused.

Only the deterministic score gate is swept; the LLM self-assessment gate is a runtime
second line applied *below* T, so the score-gate hallucination rate is an **upper bound** on
the combined system's — and the sweep needs no model calls, so it is fully reproducible.
`choose_threshold` maximises F1, tie-breaking toward lower hallucination, then lower
over-escalation, then lower T (the gentlest value on an F1 plateau).

## How to use

```bash
smartdesk eval threshold            # against the persistent ./.chroma index
smartdesk eval threshold --gold path/to/gold_set.json
```

## How it's verified

[`tests/test_eval_threshold.py`](../../../tests/test_eval_threshold.md) — the four confusion
quadrants, strict below-T escalation matching the score gate, k-monotonicity of recall and
hallucination, the F1-plateau and safety tie-breaks in `choose_threshold`, top-score reading
over a real ephemeral Chroma index, and report rendering. Offline with the `HashingEmbedder`.

Committed sweep and the chosen T: [`eval/THRESHOLD.md`](../../../eval/THRESHOLD.md).
