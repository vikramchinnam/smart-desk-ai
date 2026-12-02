"""Agent: turn an employee's question into a grounded, cited answer or a refusal.

For the walking skeleton this is the grounding gate (docs/spec.md §6.3): retrieve, keep
only chunks above a score threshold, and either answer from them with citations or
refuse. LangGraph orchestration, intent routing, and the escalation/threshold tuning of
§7 are later slices.
"""
