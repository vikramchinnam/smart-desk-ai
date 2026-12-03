# `test_eval_threshold.py`

**Seam under test:** `evaluate_threshold()` and helpers in
[`threshold.py`](../src/smartdesk/eval/threshold.md). Metric arithmetic runs on hand-set
top scores; the end-to-end read runs over a **real** ephemeral Chroma index with the
deterministic `HashingEmbedder`. No network call.

## Why we need these tests

The threshold eval is what justifies the production escalation threshold T, so its
confusion math and selection rule have to be right — a wrong tie-break or an off-by-one on
the `< T` boundary would silently mis-tune the gate between answering and refusing.

| Test | Why it exists / what it catches |
|---|---|
| `test_score_at_classifies_each_quadrant_of_the_confusion_matrix` | One question in each of TP/FP/FN/TN; precision, recall, F1, hallucination and over-escalation all computed correctly. |
| `test_escalation_uses_strict_below_threshold_matching_the_score_gate` | A top score exactly at T clears the gate (answered), mirroring `score >= min_score`; just above T it escalates. |
| `test_raising_t_is_monotonic_recall_up_hallucination_down` | Raising T escalates more: recall rises and hallucination falls. |
| `test_choose_threshold_picks_the_lowest_t_on_the_max_f1_plateau` | On a plateau of perfectly-separating thresholds the gentlest (lowest) T wins. |
| `test_choose_threshold_prefers_safety_when_f1_ties` | When F1 ties, the lower-hallucination threshold wins even if it is the higher T. |
| `test_top_scores_reads_the_rank_one_score_over_a_real_index` | Top-1 score is read per question; an on-topic question outscores a deliberate gap. |
| `test_format_report_marks_the_chosen_threshold_and_lists_every_row` | The rendered table lists every swept T, marks the chosen one, and prints the summary line. |

## How to run

```bash
uv run pytest tests/test_eval_threshold.py -v
```
