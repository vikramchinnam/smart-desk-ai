# `conftest.py`

## What it is

Shared pytest fixtures, auto-discovered by every test in `tests/`.

## Fixtures

- `required_env` — a complete set of the required configuration environment variables
  (OpenAI + Jira). Tests either set all of them (to exercise the happy path) or delete them
  (to exercise fail-fast).

## Why we need it

Several tests (`test_config.py`, `test_cli.py`) need the exact same set of required keys.
Defining it once keeps them in sync with [`config.py`](../src/smartdesk/config.md): if a
new required key is added there, this fixture is the single place to update.

## How to use

Fixtures are injected by name — add `required_env` as a test argument:

```python
def test_something(monkeypatch, required_env):
    for k, v in required_env.items():
        monkeypatch.setenv(k, v)
```
