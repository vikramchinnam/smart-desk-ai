# `config.py`

## Responsibility

Typed runtime configuration. All secrets are read from the environment (or a local
`.env`); nothing is hard-coded. `get_settings` fails fast with a single, aggregated message
naming every missing/invalid key, so the Employee-facing tooling can say exactly what to
set rather than failing deep in a later call (spec §1 "Validation by type", §10).

## Public interface (the seam)

- `Settings` — `pydantic-settings` model: OpenAI (`openai_api_key`, `openai_model`,
  `embedding_model`, `openai_timeout_seconds`, default 15, the per-request timeout; see
  [`resilience.md`](resilience.md)), `ticketing_backend` (`"jira"` | `"fake"`, default `"jira"`), `retriever`
  (`"hybrid"` | `"dense"`, default `"hybrid"`: the mode a session starts in; clients can switch
  per turn, see [`switch.md`](retrieval/switch.md)), the answer cache
  (`answer_cache_ttl_seconds`, default 3600, 0 turns it off; `answer_cache_max_entries`, default
  256; see [`cache.md`](agent/cache.md)), the backend's session limits
  (`session_ttl_seconds`, default 3600, 0 never expires; `session_max_count`, default 500; see
  [`sessions.md`](api/sessions.md)), Jira
  (`jira_*`), and storage (`chroma_path`, default `./.chroma`).
- `get_settings(env_file=".env") -> Settings` — load + validate.
- `SessionSettings` / `get_session_settings(env_file=".env")`: just the session limits, loadable
  with no secrets. `Settings` extends it. The API reads it at import, before any key is needed.
- `ConfigError` — raised with a message listing all missing/invalid keys.

## Why it's shaped this way

Validating once, up front, and aggregating all problems into one message is friendlier than
a stack trace from the first missing key. `get_settings(env_file=None)` lets tests validate
purely from monkeypatched environment variables without reading a real `.env`.

The Jira keys stay **required on the default path**, so the production config still fails
fast naming every missing key. Setting `TICKETING_BACKEND=fake` selects the in-memory
ticketing adapter and relaxes that requirement (a before-validator fills placeholder Jira
values that are never used, since the Jira adapter isn't constructed in that mode) — so the
whole agent runs end to end with no Jira credentials, for demos and offline trials (spec §10).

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
