"""Prompts for grounded answering.

The system prompt is deliberately strict: answer only from the supplied context and, if
the context does not contain the answer, say so rather than guess. This is the LLM-side
half of "grounded or escalate"; the score threshold in :mod:`smartdesk.agent.answer` is
the code-side half.
"""

from smartdesk.models import RetrievedChunk

# The exact phrase the model must emit when the context does not answer the question.
# The grounding gate (smartdesk.agent.answer) detects this to convert a prose non-answer
# into a structured refusal, so it must stay in sync with the sentence in SYSTEM_PROMPT.
INSUFFICIENT_CONTEXT = "I do not have enough information to answer that."

SYSTEM_PROMPT = (
    "You are SmartDesk, NovaTech Solutions' first-line IT and HR help desk. "
    "Answer the employee's question using ONLY the numbered context passages below. "
    "Do not use any outside knowledge. If the context does not contain the answer, reply "
    f"exactly: '{INSUFFICIENT_CONTEXT}' "
    "Be concise, professional, and empathetic. Cite the passages you used by their "
    "[number]."
)


def format_context(chunks: list[RetrievedChunk]) -> str:
    """Render retrieved chunks as a numbered context block for the prompt."""
    blocks = []
    for i, chunk in enumerate(chunks, start=1):
        where = f"{chunk.metadata.title}"
        if chunk.metadata.section:
            where += f" — {chunk.metadata.section}"
        blocks.append(f"[{i}] ({where})\n{chunk.text}")
    return "\n\n".join(blocks)
