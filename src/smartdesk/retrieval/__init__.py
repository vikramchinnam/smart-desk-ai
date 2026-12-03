"""Retrieval: turn a question into the ranked knowledge-base chunks that may answer it.

The walking skeleton ships the dense baseline (see docs/spec.md §6.2). Increment 1 adds
sparse BM25 (:mod:`~smartdesk.retrieval.sparse`) and the RRF
:class:`~smartdesk.retrieval.hybrid.HybridRetriever` that fuses it with dense; increment 2
adds the cross-encoder :class:`~smartdesk.retrieval.rerank.RerankRetriever` (T12). Each
increment is kept only if the retrieval eval's numbers earn it — see eval/BASELINE.md for
the measured ladder (the hybrid is the retained production tier; the re-ranker is measured
but not retained, the hybrid having already saturated the metric).
"""
