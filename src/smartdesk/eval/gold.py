"""Load and validate the evaluation gold set.

The gold set is a JSON array of :class:`~smartdesk.models.GoldQuestion` objects — the
labelled questions the retrieval and (later) generation evaluations score against. Labels
are at the **document** level: a question's ``relevant_doc_ids`` names the source
documents that answer it, matching the ``doc_id`` carried on every indexed chunk. The
``~10-15`` deliberately *unanswerable* questions (the GAPS topics) carry no relevant docs
and are excluded from retrieval metrics; they exist so the threshold/escalation evaluation
(T6) has negatives to score against.
"""

import json
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from smartdesk.models import GoldQuestion

_ADAPTER = TypeAdapter(list[GoldQuestion])


class GoldSetError(ValueError):
    """Raised when the gold set is missing or malformed."""


def load_gold_set(path: Path | str) -> list[GoldQuestion]:
    """Parse and validate the gold set at ``path``.

    Raises:
        GoldSetError: if the file is missing, not valid JSON, or any entry fails model
            validation (e.g. a missing ``question`` or a non-boolean ``answerable``).
    """
    file = Path(path)
    try:
        text = file.read_text(encoding="utf-8")
    except OSError as exc:
        raise GoldSetError(f"{file}: cannot read gold set: {exc}") from exc
    try:
        return _ADAPTER.validate_json(text)
    except ValidationError as exc:
        raise GoldSetError(f"{file}: invalid gold set: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise GoldSetError(f"{file}: not valid JSON: {exc}") from exc


def answerable(questions: list[GoldQuestion]) -> list[GoldQuestion]:
    """The subset with document-level relevance labels — the retrieval eval's scope.

    A question counts only if it is marked answerable *and* actually names at least one
    relevant document, so a mislabelled answerable-but-unlabelled entry is skipped rather
    than silently scored as an automatic miss.
    """
    return [q for q in questions if q.answerable and q.relevant_doc_ids]
