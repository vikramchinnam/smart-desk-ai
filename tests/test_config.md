# `test_config.py`

**Seam under test:** `get_settings()` in [`config.py`](../src/smartdesk/config.md).

## Why we need these tests

Configuration is the first thing to break for someone cloning the repo, and the spec
(§10) requires failing fast with a clear message. These tests lock in that behavior.

| Test | Why it exists / what it catches |
|---|---|
| `test_returns_settings_with_defaults_when_env_present` | Valid env → a `Settings` with the documented defaults (`gpt-4o-mini`, `text-embedding-3-small`). Catches a broken default or a renamed field. |
| `test_fails_fast_naming_a_single_missing_key` | One missing key raises `ConfigError` naming *that* key — so the user knows exactly what to set. |
| `test_fails_fast_listing_all_missing_keys` | Several missing keys are **all** listed in one message, not just the first. Catches a regression to one-at-a-time failures. |

These use `get_settings(env_file=None)` so they validate purely from environment variables
and never read a real `.env`.

## How to run

```bash
uv run pytest tests/test_config.py -v
# a single case:
uv run pytest tests/test_config.py -k fails_fast_listing
```
