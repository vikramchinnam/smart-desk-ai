"""Retrieval: turn a question into the ranked knowledge-base chunks that may answer it.

The walking skeleton ships the dense baseline (see docs/spec.md §6.2). Increment 1 adds
sparse BM25 (:mod:`~smartdesk.retrieval.sparse`) and the RRF
:class:`~smartdesk.retrieval.hybrid.HybridRetriever` that fuses it with dense; a
cross-encoder re-ranker is the later T12 increment. Each increment is kept only if the
retrieval eval's numbers earn it — see eval/BASELINE.md for the measured ladder.
"""
