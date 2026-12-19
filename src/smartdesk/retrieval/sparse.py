"""Sparse BM25 retrieval: the lexical complement to dense retrieval (docs/spec.md §6.2).

Dense retrieval matches on *meaning* and can miss a chunk that uses the exact term a
question does but phrases the surrounding text differently (an acronym, a product name, an
error code). BM25 is the classic lexical counter-weight: it ranks by weighted term overlap,
so a rare query term that appears verbatim in a chunk pulls that chunk up regardless of
semantic drift. :class:`~smartdesk.retrieval.hybrid.HybridRetriever` fuses the two.

The implementation is Okapi BM25, hand-rolled and dependency-free to match the rest of the
ingestion/retrieval stack (cf. :class:`~smartdesk.ingestion.embed.HashingEmbedder`): the
corpus is small, the formula is short, and keeping it in-process makes it deterministic and
unit-testable offline. Term statistics are precomputed once at construction from the whole
corpus (read via :meth:`~smartdesk.ingestion.index.ChromaIndex.all_chunks`).

Unlike dense cosine similarity, a BM25 score is **not** a calibrated, bounded confidence —
it is unbounded and only comparable *within* one query's ranking. So the score rides along
for ranking and diagnosis, but the escalation gate's absolute-confidence threshold is never
applied to it directly; the hybrid keeps the dense cosine for that (see hybrid.py).
"""

from __future__ import annotations

import math
import re
from collections import Counter

from smartdesk.models import ChunkMetadata, RetrievedChunk

_TOKEN = re.compile(r"[a-z0-9]+")

# Okapi BM25 parameters at their standard defaults: k1 controls term-frequency saturation,
# b controls how strongly document length normalises the score. These are robust across
# corpora and not worth tuning on a corpus this size.
_K1 = 1.5
_B = 0.75

# Ubiquitous function words carry no lexical discrimination; dropping them keeps BM25 from
# rewarding chunks that merely share "the"/"is"/"to" with the query. Mirrors the stop-word
# rationale in smartdesk.ingestion.embed.
_STOP_WORDS = frozenset(
    "a an and are as at be by do does for from how i in is it my of on or that the to "
    "was what when where which who will with you your can could should would me".split()
)


def _tokenize(text: str) -> list[str]:
    """Lowercase alphanumeric tokens with stop words removed."""
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP_WORDS]


class _Document:
    """One corpus chunk reduced to what BM25 scoring needs."""

    __slots__ = ("text", "metadata", "freqs", "length")

    def __init__(self, text: str, metadata: ChunkMetadata) -> None:
        self.text = text
        self.metadata = metadata
        self.freqs = Counter(_tokenize(text))
        self.length = sum(self.freqs.values())


class SparseRetriever:
    """BM25 lexical retrieval over an in-memory copy of the indexed corpus."""

    mode = "bm25"

    def __init__(self, corpus: list[tuple[str, ChunkMetadata]]) -> None:
        self._docs = [_Document(text, meta) for text, meta in corpus]
        n = len(self._docs)
        self._avgdl = (sum(d.length for d in self._docs) / n) if n else 0.0

        document_freq: Counter[str] = Counter()
        for doc in self._docs:
            document_freq.update(doc.freqs.keys())
        # BM25's idf with the +1 shift that keeps it non-negative even for terms in more
        # than half the corpus, so a common term never pushes a score downward.
        self._idf = {
            term: math.log(1 + (n - df + 0.5) / (df + 0.5)) for term, df in document_freq.items()
        }

    def retrieve(self, question: str, k: int = 5) -> list[RetrievedChunk]:
        """Return up to ``k`` chunks ranked by descending BM25 score."""
        query_terms = _tokenize(question)
        scored = sorted(
            ((self._score(doc, query_terms), doc) for doc in self._docs),
            key=lambda pair: pair[0],
            reverse=True,
        )
        return [
            RetrievedChunk(text=doc.text, metadata=doc.metadata, score=score, rank=rank)
            for rank, (score, doc) in enumerate(scored[:k], start=1)
        ]

    def _score(self, doc: _Document, query_terms: list[str]) -> float:
        score = 0.0
        for term in query_terms:
            freq = doc.freqs.get(term)
            if not freq:
                continue
            idf = self._idf.get(term, 0.0)
            denom = freq + _K1 * (1 - _B + _B * doc.length / self._avgdl)
            score += idf * (freq * (_K1 + 1)) / denom
        return score
