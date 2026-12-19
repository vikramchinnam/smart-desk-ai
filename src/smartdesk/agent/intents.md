# `intents.py`

## Responsibility

Classify a single conversation turn into one of SmartDesk's flows (spec §7.4) so the
LangGraph router can dispatch it.

## Public interface (the seam)

- `Intent` — the closed set of flows: `ANSWER`, `ESCALATE`, `STATUS`, `REPLY`, `SMALLTALK`,
  `OUT_OF_SCOPE`. `REPLY` is an answer or follow-up to a ticket SmartDesk just showed, such
  as answering the support team's question; it is posted as a comment.
- `IntentClassifier` (Protocol) — `classify(message, history) -> Intent`. The routing seam.
- `OpenAIIntentClassifier` — production classifier: one constrained chat call
  (`temperature=0`, a handful of tokens) returning a single label, mapped back to an
  `Intent`. An unrecognised reply falls back to `OUT_OF_SCOPE`.

## Why it's shaped this way

Routing is a seam, not a hard-wired model call, so tests inject a scripted classifier and
drive the whole graph offline with no API key (mirrors the `Answerer`/`Retriever` seams in
[`answer.py`](answer.md)). The intent set is deliberately closed: anything that isn't a KB
question, an escalation, or a status check is smalltalk or out-of-scope — both handled by
deterministic canned replies ([`prompts.py`](prompts.md)), so off-topic input is answered
gracefully and never triggers a fabricated answer (spec §10). The classification prompt
lives in [`prompts.py`](prompts.md) alongside the other agent copy.

## How it's verified

[`tests/test_graph.py`](../../../tests/test_graph.md) drives routing through a scripted
classifier, asserting each intent reaches the right flow and that smalltalk/out-of-scope
never retrieve or cite.
