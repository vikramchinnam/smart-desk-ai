"""The grounding gate: question in, grounded cited answer or explicit refusal out.

:func:`answer_question` is the public operation. It applies the two-gate "grounded or
escalate" policy from docs/spec.md §7.1:

1. **Score gate.** Retrieve candidate chunks and keep only those at or above
   ``min_score``. If nothing clears the bar (zero retrieved, or all too weak), refuse
   without calling the model.
2. **LLM self-assessment gate.** Ask the :class:`Answerer` to write prose grounded only
   in those chunks. If it reports the context is insufficient, that is also a refusal —
   semantic embeddings score almost everything moderately, so the score gate alone lets
   off-topic questions through; this gate is what catches them.

A refusal uses the exact phrase "I do not have enough information", carries no citations,
and offers a ticket. An answer pairs the model's prose with citations derived **in code**
from the chunks actually used (never invented by the model).

``min_score`` defaults to the ``T`` tuned by the threshold sweep (docs/spec.md §8.2, see
smartdesk.eval.threshold and eval/THRESHOLD.md): on the dense baseline T=0.40 maximises
escalation F1, leaving zero score-gate hallucination at 2.7% over-escalation. Re-fit this
per retrieval tier once the re-ranker lands.
"""

import re
from typing import Protocol

from pydantic import BaseModel

from smartdesk.agent.prompts import INSUFFICIENT_CONTEXT, SYSTEM_PROMPT, format_context
from smartdesk.models import Citation, RetrievedChunk
from smartdesk.resilience import OPENAI_TIMEOUT_SECONDS, call_openai, openai_client

REFUSAL = (
    "I do not have enough information to answer that from the knowledge base. "
    "Would you like me to raise a support ticket so a human can help?"
)
DEFAULT_K = 5
# T tuned by the threshold sweep on the dense baseline (eval/THRESHOLD.md).
DEFAULT_MIN_SCORE = 0.40

# Inline citation marker the model is asked to emit, e.g. "...reset it [1]." The number
# is the 1-based position of the passage in the context block (see prompts.format_context).
_CITATION_MARKER = re.compile(r"\[(\d+)\]")


class AskResult(BaseModel):
    """The outcome of a knowledge-base question: an answer with citations, or a refusal."""

    answered: bool
    answer: str
    citations: list[Citation]


class Retriever(Protocol):
    def retrieve(self, question: str, k: int = ...) -> list[RetrievedChunk]: ...


class Answerer(Protocol):
    def generate(self, question: str, chunks: list[RetrievedChunk]) -> str: ...


def retrieve_grounded(
    question: str,
    retriever: Retriever,
    *,
    k: int = DEFAULT_K,
    min_score: float = DEFAULT_MIN_SCORE,
) -> list[RetrievedChunk]:
    """The score gate: chunks retrieved for ``question`` that clear ``min_score``.

    This is the first of the two "grounded or escalate" gates (docs/spec.md §7.1), factored
    out so both the live answer path and the generation evaluation (which needs the exact
    context the answerer saw) share one definition of the score gate.
    """
    if k <= 0:
        raise ValueError(f"k must be positive, got {k}")
    return [c for c in retriever.retrieve(question, k=k) if c.score >= min_score]


def answer_from_grounded(
    question: str, grounded: list[RetrievedChunk], answerer: Answerer
) -> AskResult:
    """Apply the LLM self-assessment gate to pre-gated chunks and build the result.

    ``grounded`` is the output of :func:`retrieve_grounded`. Empty grounded is a refusal
    (nothing cleared the score gate); otherwise the answerer writes prose and, unless it
    judges the context insufficient, the citations are derived in code from the chunks it
    actually cited.
    """
    if not grounded:
        return AskResult(answered=False, answer=REFUSAL, citations=[])
    answer = answerer.generate(question, grounded)
    if _declines(answer):
        return AskResult(answered=False, answer=REFUSAL, citations=[])
    return AskResult(answered=True, answer=answer, citations=_citations(_used(answer, grounded)))


def answer_question(
    question: str,
    retriever: Retriever,
    answerer: Answerer,
    *,
    k: int = DEFAULT_K,
    min_score: float = DEFAULT_MIN_SCORE,
) -> AskResult:
    """Retrieve, gate on score, and answer from context or refuse."""
    grounded = retrieve_grounded(question, retriever, k=k, min_score=min_score)
    return answer_from_grounded(question, grounded, answerer)


def _declines(answer: str) -> bool:
    """True when the model judged the context insufficient (see prompts.SYSTEM_PROMPT)."""
    return INSUFFICIENT_CONTEXT.rstrip(".").lower() in answer.lower()


def _used(answer: str, grounded: list[RetrievedChunk]) -> list[RetrievedChunk]:
    """The grounded chunks the answer cited by [number], or all of them if it cited none.

    Citing only the passages the model drew on keeps the printed sources honest rather
    than listing every chunk that merely cleared the score gate.
    """
    cited = {int(n) for n in _CITATION_MARKER.findall(answer)}
    used = [grounded[i - 1] for i in sorted(cited) if 1 <= i <= len(grounded)]
    return used or grounded


def _citations(chunks: list[RetrievedChunk]) -> list[Citation]:
    citations: list[Citation] = []
    seen: set[tuple[str, str | None]] = set()
    for chunk in chunks:
        key = (chunk.metadata.doc_id, chunk.metadata.section)
        if key in seen:
            continue
        seen.add(key)
        citations.append(
            Citation(
                doc_id=chunk.metadata.doc_id,
                title=chunk.metadata.title,
                section=chunk.metadata.section,
            )
        )
    return citations


class OpenAIAnswerer:
    """Production answerer backed by an OpenAI chat model, grounded on the context."""

    def __init__(
        self, api_key: str, model: str = "gpt-4o-mini", *, timeout: float = OPENAI_TIMEOUT_SECONDS
    ) -> None:
        self._client = openai_client(api_key, timeout=timeout)
        self._model = model

    def generate(self, question: str, chunks: list[RetrievedChunk]) -> str:
        response = call_openai(
            lambda: self._client.chat.completions.create(
                model=self._model,
                temperature=0,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": f"Context:\n{format_context(chunks)}\n\nQuestion: {question}",
                    },
                ],
            ),
            part="answer",
        )
        return (response.choices[0].message.content or "").strip()
