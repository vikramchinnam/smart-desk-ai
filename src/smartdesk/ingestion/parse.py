"""Parse knowledge-base source documents into typed :class:`ParsedDoc` values.

Two source formats are supported, both carrying the
:class:`~smartdesk.models.ChunkMetadata` identity fields (``doc_id``, ``title``,
``domain``, ``doc_type``):

* **Markdown** with a small ``---`` front-matter block (prose, procedures, tables).
* **JSON Q&A** — a ``faq`` document listing ``{question, answer}`` pairs. Each pair is
  rendered as a ``## question`` section so the existing section chunker yields one
  citable chunk per pair.

The ``source`` is derived from the file's path relative to the knowledge-base root so
citations point back at a stable, human-readable location. PDFs may be committed to the
knowledge base for format diversity but are not parsed here yet (see ticket T4); they are
skipped by :func:`parse_kb`.
"""

import json
from pathlib import Path

from pydantic import BaseModel, ValidationError

from smartdesk.models import DocType, Domain

_REQUIRED_KEYS = ("doc_id", "title", "domain", "doc_type")
_FENCE = "---"


class ParseError(ValueError):
    """Raised when a source document is missing or has malformed front-matter."""


class ParsedDoc(BaseModel):
    """A source document after front-matter extraction, before chunking."""

    doc_id: str
    title: str
    domain: Domain
    doc_type: DocType
    source: str
    body: str


def parse_markdown(text: str, source: str) -> ParsedDoc:
    """Parse one Markdown document's front-matter and body.

    Raises:
        ParseError: if the front-matter fence is absent, a required key is missing,
            or a value fails model validation (e.g. an unknown ``domain``).
    """
    front_matter, body = _split_front_matter(text, source)
    fields = _parse_front_matter(front_matter, source)
    missing = [key for key in _REQUIRED_KEYS if key not in fields]
    if missing:
        raise ParseError(f"{source}: front-matter missing required key(s): {', '.join(missing)}")
    try:
        return ParsedDoc(source=source, body=body.strip(), **fields)
    except ValidationError as exc:
        raise ParseError(f"{source}: invalid front-matter: {exc}") from exc


def parse_json(text: str, source: str) -> ParsedDoc:
    """Parse one JSON Q&A document into a ``faq`` :class:`ParsedDoc`.

    The pairs are rendered into a Markdown body (``## question`` + answer) so the shared
    section chunker produces one citable chunk per pair.

    Raises:
        ParseError: if the text is not valid JSON, a required key is missing, ``qa`` is
            absent/empty, or a value fails model validation.
    """
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ParseError(f"{source}: invalid JSON: {exc}") from exc
    missing = [key for key in (*_REQUIRED_KEYS, "qa") if key not in data]
    if missing:
        raise ParseError(f"{source}: missing required key(s): {', '.join(missing)}")
    pairs = data["qa"]
    if not isinstance(pairs, list) or not pairs:
        raise ParseError(f"{source}: 'qa' must be a non-empty list of question/answer pairs")
    try:
        body = "\n\n".join(f"## {pair['question']}\n\n{pair['answer']}" for pair in pairs)
    except (KeyError, TypeError) as exc:
        raise ParseError(f"{source}: each 'qa' item needs 'question' and 'answer': {exc}") from exc
    try:
        return ParsedDoc(
            doc_id=data["doc_id"],
            title=data["title"],
            domain=data["domain"],
            doc_type=data["doc_type"],
            source=source,
            body=body,
        )
    except ValidationError as exc:
        raise ParseError(f"{source}: invalid metadata: {exc}") from exc


def parse_kb(kb_dir: Path | str) -> list[ParsedDoc]:
    """Parse every content document under ``kb_dir`` (recursively), sorted by path.

    Markdown (with front-matter) and JSON Q&A files are parsed. Skipped: committed PDFs
    (parsed in a later slice), and Markdown prose with no front-matter fence — that is
    documentation (e.g. ``SOURCES.md``, ``GAPS.md``), not knowledge-base content.
    Markdown that *does* start a front-matter block but is malformed still raises.
    """
    root = Path(kb_dir)
    docs: list[ParsedDoc] = []
    for path in sorted(root.rglob("*")):
        suffix = path.suffix.lower()
        if not path.is_file() or suffix not in (".md", ".json"):
            continue  # directories, committed PDFs, etc.
        text = path.read_text(encoding="utf-8")
        if suffix == ".md" and not text.lstrip("﻿").lstrip().startswith(_FENCE):
            continue  # Markdown without front-matter is documentation, not content
        source = path.relative_to(root).as_posix()
        docs.append((parse_json if suffix == ".json" else parse_markdown)(text, source=source))
    return docs


def _split_front_matter(text: str, source: str) -> tuple[str, str]:
    stripped = text.lstrip("﻿")  # tolerate a UTF-8 BOM
    if not stripped.startswith(_FENCE):
        raise ParseError(f"{source}: document does not begin with a '---' front-matter block")
    # Skip the opening fence line, then split on the closing fence.
    after_open = stripped.split("\n", 1)[1] if "\n" in stripped else ""
    parts = after_open.split(f"\n{_FENCE}", 1)
    if len(parts) != 2:
        raise ParseError(f"{source}: front-matter block is not closed with '---'")
    front_matter, rest = parts
    # Drop the remainder of the closing fence line.
    body = rest.split("\n", 1)[1] if "\n" in rest else ""
    return front_matter, body


def _parse_front_matter(front_matter: str, source: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in front_matter.splitlines():
        if not line.strip():
            continue
        if ":" not in line:
            raise ParseError(f"{source}: malformed front-matter line: {line!r}")
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields
