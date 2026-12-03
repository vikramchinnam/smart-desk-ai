"""Evaluation: the measuring instruments that make retrieval and answering quality visible.

T5 ships the dense-retrieval control: a doc-level-labelled gold set
(:mod:`smartdesk.eval.gold`) and a retrieval evaluation reporting Hit@k and MRR
(:mod:`smartdesk.eval.retrieval`). T6 adds the threshold evaluation
(:mod:`smartdesk.eval.threshold`), which sweeps the escalation threshold T and tunes it
from the escalation curve. A later slice adds generation evaluation (T13); the hybrid
(T11) and re-ranker (T12) increments are measured against the baseline numbers T5 records.
"""
