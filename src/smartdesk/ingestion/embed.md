# `embed.py`

## Responsibility

Turn text into dense vectors. `Embedder` is the seam the rest of the system depends on;
two adapters implement it.

## Public interface (the seam)

- `Embedder` (Protocol) — `embed_documents(texts) -> list[list[float]]`,
  `embed_query(text) -> list[float]`. Documents and queries share one vector space.
- `OpenAIEmbedder(api_key, model="text-embedding-3-small")` — the production path.
- `HashingEmbedder(dim=256)` — deterministic, dependency-free embedder for offline tests
  and runs.

## Why it's shaped this way

Hiding embeddings behind a Protocol lets tests and offline runs avoid the network while
production uses OpenAI (spec §1 "Seams over integrations"). `HashingEmbedder` maps a bag of
word tokens into a fixed-width, L2-normalized vector, so token overlap surfaces as cosine
similarity — enough signal to exercise retrieval and the grounding gate deterministically.
It uses a **stable** hash (not Python's salted `hash()`) so a vector is identical across
processes, which matters because ingestion and querying run separately. Common stop-words
are dropped; otherwise ubiquitous function words dominate the vector and every document
looks similar to every query, defeating the score threshold.

## How to use

```python
from smartdesk.ingestion.embed import OpenAIEmbedder, HashingEmbedder
prod = OpenAIEmbedder(api_key, "text-embedding-3-small")
fake = HashingEmbedder()          # offline / tests
```

## How it's verified

[`tests/test_embed.py`](../../../tests/test_embed.md) — determinism, unit-normalization,
overlap→higher cosine, and fixed dimension. The OpenAI adapter is a thin wrapper and is
not unit-tested (it sits behind this seam).
