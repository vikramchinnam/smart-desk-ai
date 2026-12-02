"""Behavior of the deterministic HashingEmbedder used for offline tests/runs."""

import math

from smartdesk.ingestion.embed import HashingEmbedder


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_embedding_is_deterministic() -> None:
    embedder = HashingEmbedder()
    assert embedder.embed_query("reset my password") == embedder.embed_query("reset my password")


def test_embedding_is_unit_normalized() -> None:
    [vec] = HashingEmbedder().embed_documents(["how do I reset my password"])
    assert math.isclose(math.sqrt(sum(x * x for x in vec)), 1.0, abs_tol=1e-9)


def test_overlapping_text_is_closer_than_disjoint_text() -> None:
    embedder = HashingEmbedder()
    query = embedder.embed_query("how do I reset my forgotten password")
    [related] = embedder.embed_documents(["reset a forgotten password from the portal"])
    [unrelated] = embedder.embed_documents(["the cafeteria lunch menu for this week"])
    assert _cosine(query, related) > _cosine(query, unrelated)


def test_vectors_share_a_fixed_dimension() -> None:
    embedder = HashingEmbedder(dim=128)
    vectors = embedder.embed_documents(["alpha beta", "gamma"])
    assert all(len(v) == 128 for v in vectors)
    assert len(embedder.embed_query("delta")) == 128
