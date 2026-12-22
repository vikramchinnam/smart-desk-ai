"""Demo prompts: ready-made messages for the console's "Try these" panel.

Each prompt is grouped by what it demonstrates (meaning beats keywords, exact words help,
a deliberate gap is refused, …), may switch the knowledge-base search mode before it is
sent, and says what the audience should expect. ``expect`` records, per search mode, whether
the score gate lets the question through and which document should rank first, so
``smartdesk eval demo-prompts`` can re-check every claim against the live index.

``intent`` is the route the intent classifier should pick for the prompt as a first message;
the check verifies that too, since a prompt routed to a ticket never reaches the search.

The prompts live in ``demo_prompts.json`` beside this module, so adding one needs no code.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from smartdesk.agent.intents import Intent
from smartdesk.retrieval.switch import SearchMode

DEFAULT_PATH = Path(__file__).with_name("demo_prompts.json")

# The retrieval modes an expectation can name. Compare mode answers from the hybrid, so its
# claims are written against ``hybrid`` (and ``dense`` for the side-by-side).
CheckedMode = Literal["dense", "bm25", "hybrid"]


class Expectation(BaseModel):
    """What one search mode should do with a prompt."""

    answered: bool
    """Whether a passage clears the score cut-off, so SmartDesk answers rather than refuses."""
    doc: str | None = None
    """The document expected to rank first; not checked when omitted."""


class DemoPrompt(BaseModel):
    """One clickable prompt."""

    text: str = Field(min_length=1)
    mode: SearchMode | None = None
    """The search mode to switch to before sending; None keeps the console's current mode."""
    note: str = Field(min_length=1)
    """What to expect, shown beside the prompt and again when it is sent."""
    intent: Intent
    """The route the intent classifier should pick, as the first message of a session."""
    expect: dict[CheckedMode, Expectation] = Field(default_factory=dict)


class DemoGroup(BaseModel):
    """A titled set of prompts that demonstrate the same thing."""

    title: str = Field(min_length=1)
    blurb: str = Field(min_length=1)
    prompts: list[DemoPrompt] = Field(min_length=1)


class DemoPromptsError(ValueError):
    """The demo-prompts file is missing or malformed."""


def load_demo_prompts(path: Path = DEFAULT_PATH) -> list[DemoGroup]:
    """Read and validate the demo prompts.

    Raises:
        DemoPromptsError: if the file is missing, is not JSON, or does not match the schema.
    """
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [DemoGroup.model_validate(group) for group in raw["groups"]]
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValidationError) as exc:
        raise DemoPromptsError(f"Could not load demo prompts from {path}: {exc}") from exc
