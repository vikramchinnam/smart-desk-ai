"""Retrieval: turn a question into the ranked knowledge-base chunks that may answer it.

The walking skeleton ships the dense baseline (see docs/spec.md §6.2); BM25, hybrid
fusion, and a cross-encoder re-ranker are later, evidence-driven increments.
"""
