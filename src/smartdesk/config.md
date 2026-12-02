# `config.py`

## Responsibility

Typed runtime configuration. All secrets are read from the environment (or a local
`.env`); nothing is hard-coded. `get_settings` fails fast with a single, aggregated message
naming every missing/invalid key, so the Employee-facing tooling can say exactly what to
set rather than failing deep in a later call (spec §1 "Validation by type", §10).

## Public interface (the seam)

- `Settings` — `pydantic-settings` model: OpenAI (`openai_api_key`, `openai_model`,
  `embedding_model`), Jira (`jira_*`), and storage (`chroma_path`, default `./.chroma`).
- `get_settings(env_file=".env") -> Settings` — load + validate.
- `ConfigError` — raised with a message listing all missing/invalid keys.

## Why it's shaped this way

Validating once, up front, and aggregating all problems into one message is friendlier than
a stack trace from the first missing key. `get_settings(env_file=None)` lets tests validate
purely from monkeypatched environment variables without reading a real `.env`.

## How to use

```bash
smartdesk check          # validates config, lists any missing keys
```

```python
from smartdesk.config import get_settings
settings = get_settings()
```

## How it's verified

[`tests/test_config.py`](../../tests/test_config.md) — defaults when env present, fail-fast
naming a single missing key, and fail-fast listing all missing keys.
