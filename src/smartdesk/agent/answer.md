# `answer.py`

## Responsibility

The grounding gate: question in, Grounded Answer with Citations or an explicit refusal out.
This is the code-side enforcement of "grounded or escalate".

## Public interface (the seam)

- `answer_question(question, retriever, answerer, *, k=5, min_score=0.40) -> AskResult`
- `AskResult` — `answered: bool`, `answer: str`, `citations: list[Citation]`.
- `Answerer` (Protocol) — `generate(question, chunks) -> str`.
- `OpenAIAnswerer(api_key, model="gpt-4o-mini")` — production answerer (temperature 0).
- `REFUSAL` — the exact refusal message (contains "I do not have enough information").

## Why it's shaped this way — two gates

Spec §7.1's "grounded or escalate" is enforced in **two** gates:

1. **Score gate.** Keep only retrieved chunks at or above `min_score`. Nothing clears the
   bar (zero retrieved, or all too weak) → refuse without calling the model.
2. **LLM self-assessment gate.** Ask the `Answerer` to write prose grounded only in those
   chunks; if it reports the context insufficient, that is also a refusal.

The second gate exists because semantic embeddings score almost everything moderately, so
the score gate alone lets off-topic questions through — verified: a retrieval-only gate
returns a (correct-looking) answer for an out-of-scope question on the real OpenAI path.

**Citations are derived in code**, never invented by the model: `_used()` reads the `[n]`
markers the answer emitted and cites only those chunks (falling back to all grounded chunks
if it cited none), then `_citations()` de-dups by `(doc_id, section)`.

> `min_score` defaults to **T = 0.40**, tuned by the threshold eval (spec §8.2): the
> F1-optimal escalation threshold on the dense baseline — zero score-gate hallucination at
> 2.7% over-escalation. See [`eval/THRESHOLD.md`](../../../eval/THRESHOLD.md); re-fit per
> retrieval tier.

## How to use

```python
from smartdesk.agent.answer import answer_question, OpenAIAnswerer
result = answer_question(question, retriever, OpenAIAnswerer(api_key))
```

## How it's verified

[`tests/test_answer.py`](../../../tests/test_answer.md) — both gates, citation scoping and
dedup, the answerer-not-called-on-refusal guarantee, and `k` validation.
