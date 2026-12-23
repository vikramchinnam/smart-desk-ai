"""Intent classification: which of SmartDesk's flows a message belongs to (spec §7.4).

The LangGraph conversation routes every turn to one of a small, fixed set of intents. The
classifier is a **seam** — an :class:`IntentClassifier` protocol — so the graph depends on
the capability, not on the model. Production uses :class:`OpenAIIntentClassifier`; tests
inject a scripted classifier and drive the whole graph offline, with no API key.

The intent set is deliberately closed. Anything that is neither a knowledge-base question,
an escalation, nor a status check is a greeting / small talk (:attr:`Intent.SMALLTALK`) or
out of scope (:attr:`Intent.OUT_OF_SCOPE`) — both answered by deterministic canned nodes, so
off-topic input is handled gracefully and never triggers a fabricated answer.
"""

from enum import StrEnum
from typing import Protocol

from smartdesk.agent.prompts import INTENT_SYSTEM_PROMPT
from smartdesk.resilience import OPENAI_TIMEOUT_SECONDS, call_openai, openai_client


class Intent(StrEnum):
    """The flow a single conversation turn routes to (spec §7.4)."""

    ANSWER = "answer"  # a knowledge-base question → grounded, cited answer or refusal
    ESCALATE = "escalate"  # raise a support ticket for something we can't answer
    STATUS = "status"  # check the status of tickets the employee has raised
    REPLY = "reply"  # answer / follow up on a ticket shown earlier (posted as a comment)
    SMALLTALK = "smalltalk"  # greetings, thanks, pleasantries
    OUT_OF_SCOPE = "out_of_scope"  # not IT/HR help desk business


class IntentClassifier(Protocol):
    """Classifies a message into one :class:`Intent`, given the conversation so far."""

    def classify(self, message: str, history: list[tuple[str, str]]) -> Intent:
        """Return the intent of ``message``. ``history`` is ``(role, text)`` turns, oldest first."""
        ...


# Mapping of the model's single-word reply back to an Intent. Kept permissive so a stray
# label never crashes routing — an unrecognised reply falls back to OUT_OF_SCOPE, which is
# handled gracefully rather than fabricating an answer.
_LABELS = {intent.value: intent for intent in Intent}


class OpenAIIntentClassifier:
    """Production classifier: a single constrained chat call returning one intent label."""

    def __init__(
        self, api_key: str, model: str = "gpt-4o-mini", *, timeout: float = OPENAI_TIMEOUT_SECONDS
    ) -> None:
        self._client = openai_client(api_key, timeout=timeout)
        self._model = model

    def classify(self, message: str, history: list[tuple[str, str]]) -> Intent:
        response = call_openai(
            lambda: self._client.chat.completions.create(
                model=self._model,
                temperature=0,
                max_tokens=4,
                messages=[
                    {"role": "system", "content": INTENT_SYSTEM_PROMPT},
                    {"role": "user", "content": _with_history(message, history)},
                ],
            ),
            part="classifier",
        )
        reply = (response.choices[0].message.content or "").strip().lower()
        return _LABELS.get(reply, Intent.OUT_OF_SCOPE)


def _with_history(message: str, history: list[tuple[str, str]]) -> str:
    """Render the latest message with a little prior context to disambiguate intent."""
    if not history:
        return message
    recent = "\n".join(f"{role}: {text}" for role, text in history[-4:])
    return f"Conversation so far:\n{recent}\n\nClassify this new message:\n{message}"
