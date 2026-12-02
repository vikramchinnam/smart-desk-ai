# `test_retrieval.py`

**Seam under test:** `DenseRetriever.retrieve()` in
[`dense.py`](../src/smartdesk/retrieval/dense.md), over a **real** Chroma index
([`index.py`](../src/smartdesk/ingestion/index.md)).

## Why we need these tests

This is the one place the real ChromaDB round-trip (add → query, cosine ranking, metadata
rebuild, persistence) is exercised. It runs against an ephemeral/temp index with the
deterministic `HashingEmbedder`, so it's real Chroma but offline and repeatable.

| Test | Why it exists / what it catches |
|---|---|
| `test_retrieve_ranks_the_relevant_chunk_first` | The password-reset chunk ranks #1 for a password question; ranks are `1..k`; score is in `[0,1]` and descending. |
| `test_off_topic_query_scores_below_an_on_topic_query` | A deliberate-gap question (parking) scores clearly below an on-topic one — this separation is what makes the score gate viable. |
| `test_index_persists_across_reopen` | Reopening a `persistent` index at the same path recovers the chunks — proves AC-1's "persistent" claim. |
| `test_reingesting_the_same_chunks_is_idempotent` | Re-adding the same chunks keeps the count stable (stable ids + upsert), so `smartdesk ingest` is re-runnable. |

> This file is the slowest in the suite (seconds) because it spins up Chroma clients.

## How to run

```bash
uv run pytest tests/test_retrieval.py -v
```
