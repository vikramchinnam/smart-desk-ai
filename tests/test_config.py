"""Behavior of configuration loading at the get_settings() seam."""

import pytest

from smartdesk.config import ConfigError, Settings, get_settings

REQUIRED_ENV = {
    "OPENAI_API_KEY": "sk-test",
    "JIRA_BASE_URL": "https://novatech.atlassian.net",
    "JIRA_EMAIL": "admin@novatech.example",
    "JIRA_API_TOKEN": "token-123",
    "JIRA_PROJECT_KEY": "SD",
}


def _set_all(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in REQUIRED_ENV.items():
        monkeypatch.setenv(key, value)


def test_returns_settings_with_defaults_when_env_present(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_all(monkeypatch)
    settings = get_settings(env_file=None)
    assert isinstance(settings, Settings)
    assert settings.openai_api_key == "sk-test"
    assert settings.openai_model == "gpt-4o-mini"
    assert settings.embedding_model == "text-embedding-3-small"
    assert settings.jira_project_key == "SD"


def test_fails_fast_naming_a_single_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_all(monkeypatch)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(ConfigError) as exc:
        get_settings(env_file=None)
    assert "OPENAI_API_KEY" in str(exc.value)


def test_fails_fast_listing_all_missing_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in REQUIRED_ENV:
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(ConfigError) as exc:
        get_settings(env_file=None)
    message = str(exc.value)
    assert "OPENAI_API_KEY" in message
    assert "JIRA_BASE_URL" in message
