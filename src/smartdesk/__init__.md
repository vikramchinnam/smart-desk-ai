# `__init__.py` — `smartdesk` package

## Responsibility

Marks `smartdesk` as a package and exposes the package version as `__version__` (consumed
by the `smartdesk version` CLI command).

## Layout

| Area | Doc |
|---|---|
| Configuration | [`config.md`](config.md) |
| Domain models | [`models.md`](models.md) |
| CLI | [`cli.md`](cli.md) |
| Ingestion | [`ingestion/__init__.md`](ingestion/__init__.md) |
| Retrieval | [`retrieval/__init__.md`](retrieval/__init__.md) |
| Agent (grounding) | [`agent/__init__.md`](agent/__init__.md) |

There is nothing else to test here; the version string is asserted indirectly by
[`tests/test_cli.py`](../../tests/test_cli.md).
