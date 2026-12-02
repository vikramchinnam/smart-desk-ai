"""Parse knowledge-base source documents into typed :class:`ParsedDoc` values.

A source document is Markdown with a small ``---`` front-matter block carrying the
:class:`~smartdesk.models.ChunkMetadata` identity fields (``doc_id``, ``title``,
``domain``, ``doc_type``). The ``source`` is derived from the file's path relative to
the knowledge-base root so citations point back at a stable, human-readable location.
"""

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


def parse_kb(kb_dir: Path | str) -> list[ParsedDoc]:
    """Parse every ``*.md`` document under ``kb_dir`` (recursively), sorted by path."""
    root = Path(kb_dir)
    docs: list[ParsedDoc] = []
    for path in sorted(root.rglob("*.md")):
        source = path.relative_to(root).as_posix()
        docs.append(parse_markdown(path.read_text(encoding="utf-8"), source=source))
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
