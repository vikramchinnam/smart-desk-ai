# `test_embed.py`

**Seam under test:** `HashingEmbedder` in
[`embed.py`](../src/smartdesk/ingestion/embed.md).

## Why we need these tests

`HashingEmbedder` is the deterministic stand-in that lets the whole retrieval + grounding
path be tested offline. These tests pin the properties the rest of the suite relies on —
if they break, retrieval tests become meaningless.

| Test | Why it exists / what it catches |
|---|---|
| `test_embedding_is_deterministic` | Same text → identical vector. Critical: ingestion and querying run in separate processes, so a salted hash would break retrieval silently. |
| `test_embedding_is_unit_normalized` | Vectors are L2-normalized, so cosine similarity is well-behaved. |
| `test_overlapping_text_is_closer_than_disjoint_text` | Token overlap → higher cosine. This is the signal the score gate thresholds on. |
| `test_vectors_share_a_fixed_dimension` | All vectors share the configured dimension. |

> The `OpenAIEmbedder` adapter is **not** unit-tested — it's a thin network wrapper behind
> the `Embedder` seam, exercised only in real end-to-end runs.

## How to run

```bash
uv run pytest tests/test_embed.py -v
```
