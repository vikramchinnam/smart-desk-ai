"""Demo-prompt check: does every "Try these" prompt still do what its note promises?

For each prompt and each search mode it makes a claim about, the prompt is searched in that
mode and compared with the expectation: whether the **score gate** lets it through (any of
the top ``k`` passages at or above the cut-off, exactly as ``retrieve_grounded`` decides)
and, when named, which document ranks first. A claim that holds but sits within ``margin``
of the cut-off is flagged *thin*: on stage, a small wobble in the embeddings could flip it.

Each prompt's route is checked too: the intent classifier must pick the prompt's ``intent``
when it is the first message of a session, because a prompt routed to a ticket never
reaches the search at all. The answer model's own "not in the context" refusal (the second
gate) is not checked.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from smartdesk.agent.answer import DEFAULT_K, DEFAULT_MIN_SCORE
from smartdesk.agent.intents import Intent, IntentClassifier
from smartdesk.models import RetrievedChunk
from smartdesk.retrieval.switch import SearchMode
from smartdesk.ui.demo_prompts import CheckedMode, DemoGroup, Expectation

DEFAULT_MARGIN = 0.03


class ModeRetriever(Protocol):
    """A retriever whose search mode can be switched (satisfied by SwitchableRetriever)."""

    def use(self, mode: SearchMode) -> None: ...

    def retrieve(self, question: str, k: int = ...) -> list[RetrievedChunk]: ...


@dataclass(frozen=True)
class RouteCheck:
    """Where the intent classifier sends a prompt, against where it should."""

    group: str
    text: str
    expected: Intent
    got: Intent

    @property
    def passed(self) -> bool:
        return self.got == self.expected


@dataclass(frozen=True)
class PromptCheck:
    """One prompt's claim about one search mode, and what the search actually did."""

    group: str
    text: str
    mode: CheckedMode
    expected: Expectation
    top_doc: str | None
    best_score: float
    passed: bool
    thin: bool


def check_demo_prompts(
    groups: list[DemoGroup],
    retriever: ModeRetriever,
    *,
    k: int = DEFAULT_K,
    min_score: float = DEFAULT_MIN_SCORE,
    margin: float = DEFAULT_MARGIN,
) -> list[PromptCheck]:
    """Search every prompt in every mode it makes a claim about and score the claim."""
    checks = []
    for group in groups:
        for prompt in group.prompts:
            for mode, expected in prompt.expect.items():
                retriever.use(mode)
                hits = retriever.retrieve(prompt.text, k=k)
                top_doc = hits[0].metadata.doc_id if hits else None
                best = max((hit.score for hit in hits), default=0.0)
                answered = best >= min_score
                doc_ok = expected.doc is None or expected.doc == top_doc
                checks.append(
                    PromptCheck(
                        group=group.title,
                        text=prompt.text,
                        mode=mode,
                        expected=expected,
                        top_doc=top_doc,
                        best_score=best,
                        passed=answered == expected.answered and doc_ok,
                        thin=abs(best - min_score) < margin,
                    )
                )
    return checks


def check_routes(groups: list[DemoGroup], classifier: IntentClassifier) -> list[RouteCheck]:
    """Classify every prompt as the first message of a session."""
    return [
        RouteCheck(group.title, prompt.text, prompt.intent, classifier.classify(prompt.text, []))
        for group in groups
        for prompt in group.prompts
    ]


def format_routes(routes: list[RouteCheck]) -> str:
    """An aligned table of every prompt's route, then a one-line verdict."""
    lines = [f"{'Prompt':52}  {'Expected':12}  {'Got':12}  Result"]
    for r in routes:
        result = "ok" if r.passed else "FAIL"
        lines.append(f"{r.text[:52]:52}  {r.expected:12}  {r.got:12}  {result}")
    failed = sum(not r.passed for r in routes)
    lines.append("")
    lines.append(
        f"{len(routes) - failed}/{len(routes)} prompts route as expected"
        + (f"; {failed} FAILED" if failed else "")
        + "."
    )
    return "\n".join(lines)


def format_report(checks: list[PromptCheck], *, min_score: float = DEFAULT_MIN_SCORE) -> str:
    """An aligned table of every claim, then a one-line verdict."""
    lines = [f"{'Prompt':52}  {'Mode':6}  {'Expected':26}  {'Got':32}  Result"]
    for c in checks:
        want = ("answered" if c.expected.answered else "refused") + (
            f" · {c.expected.doc}" if c.expected.doc else ""
        )
        got = f"{c.best_score:.2f} · {c.top_doc}"
        result = "ok" if c.passed else "FAIL"
        if c.passed and c.thin:
            result = "ok (thin)"
        lines.append(f"{c.text[:52]:52}  {c.mode:6}  {want[:26]:26}  {got[:32]:32}  {result}")
    failed = sum(not c.passed for c in checks)
    thin = sum(c.passed and c.thin for c in checks)
    lines.append("")
    lines.append(
        f"{len(checks) - failed}/{len(checks)} claims hold at the {min_score:.2f} cut-off"
        + (f"; {thin} within {DEFAULT_MARGIN:.2f} of it (thin)" if thin else "")
        + (f"; {failed} FAILED" if failed else "")
        + "."
    )
    return "\n".join(lines)
