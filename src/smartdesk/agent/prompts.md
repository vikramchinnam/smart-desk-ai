# `prompts.py`

## Responsibility

The prompts and canned replies for the agent: grounded answering, intent routing, and the
deterministic smalltalk / out-of-scope messages, plus a helper to render retrieved chunks
into a numbered context block.

## Public interface

- `SYSTEM_PROMPT` — instructs the model to answer using **only** the numbered context, to
  reply with an exact sentinel when the context is insufficient, and to cite passages by
  `[number]`. A message that only names a topic ("tax declaration") gets a short overview
  of what the context says about that exact topic, or the sentinel if it says nothing.
- `INSUFFICIENT_CONTEXT` — the exact sentinel sentence. The grounding gate's `_declines()`
  detects it, so it **must stay in sync** with the sentence embedded in `SYSTEM_PROMPT`
  (they are built from the one constant to keep them aligned).
- `INTENT_SYSTEM_PROMPT` — the router prompt ([`intents.py`](intents.md)): classify a turn
  into exactly one `Intent` label and reply with the label only. `answer` explicitly covers
  workplace questions (office facilities such as parking, travel, relocation), because the
  deliberate knowledge-base gaps (`kb/GAPS.md`) must reach the knowledge base, be refused,
  and get a ticket offer. The out-of-scope canned reply offers no ticket. A short message
  that only names a topic ("tax declaration") counts as a question, judged on its own, and
  when unsure between `answer` and `out_of_scope` the router picks `answer`.
- `SMALLTALK_REPLY` / `OUT_OF_SCOPE_REPLY` — fixed canned replies for greetings and
  off-topic messages. Never model output, so they cannot hallucinate (spec §10).
- `format_context(chunks) -> str` — renders chunks as `[1] (Title — Section)\n<text>` …

## Why it's shaped this way

The strict prompt is the LLM-side half of "grounded or escalate"; the score threshold in
[`answer.py`](answer.md) is the code-side half. The `[number]` convention is what lets the
gate map the model's citations back to specific chunks in code.

## How it's verified

Indirectly, through the answerer behavior tested in
[`tests/test_answer.py`](../../../tests/test_answer.md). The prompt text itself is not
asserted (it's tuning copy, not behavior).
