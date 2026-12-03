# `test_eval_retrieval.py`

**Seam under test:** `evaluate_retrieval()` and helpers in
[`retrieval.py`](../src/smartdesk/eval/retrieval.md), over a **real** ephemeral Chroma
index with the deterministic `HashingEmbedder`.

## Why we need these tests

The eval is the measuring instrument other retrieval work is judged by, so its arithmetic
has to be right. These run offline (no network) against a tiny hand-built index — the
password document is split into two chunks so the chunk→document collapsing is actually
exercised.

| Test | Why it exists / what it catches |
|---|---|
| `test_ranked_doc_ids_collapses_chunks_to_unique_docs_in_rank_order` | Two chunks of one doc collapse to a single `doc_id` kept at its best rank — the doc-level step the whole metric depends on. |
| `test_first_relevant_rank_finds_first_match_or_none` | 1-based rank of the first relevant doc, `None` when absent. |
| `test_aggregate_rewards_top_rank_and_is_monotonic_in_k` | Hit@k / MRR@k means are correct, Hit@k is non-decreasing in `k`, and a never-retrieved question drags the mean down. |
| `test_evaluate_retrieval_scores_overall_and_per_category` | Unanswerable negatives are excluded; per-category groups are formed; counts match. |
| `test_format_report_renders_every_k_and_group` | The rendered table shows every `k` and the Overall block. |

## How to run

```bash
uv run pytest tests/test_eval_retrieval.py -v
```
