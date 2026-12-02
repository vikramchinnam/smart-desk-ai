"""Behavior of configuration loading at the get_settings() seam."""

import pytest

from smartdesk.config import ConfigError, Settings, get_settings


def test_returns_settings_with_defaults_when_env_present(
    monkeypatch: pytest.MonkeyPatch, required_env: dict[str, str]
) -> None:
    for key, value in required_env.items():
        monkeypatch.setenv(key, value)
    settings = get_settings(env_file=None)
    assert isinstance(settings, Settings)
    assert settings.openai_api_key == "sk-test"
    assert settings.openai_model == "gpt-4o-mini"
    assert settings.embedding_model == "text-embedding-3-small"
    assert settings.jira_project_key == "SD"


def test_fails_fast_naming_a_single_missing_key(
    monkeypatch: pytest.MonkeyPatch, required_env: dict[str, str]
) -> None:
    for key, value in required_env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(ConfigError) as exc:
        get_settings(env_file=None)
    assert "OPENAI_API_KEY" in str(exc.value)


def test_fails_fast_listing_all_missing_keys(
    monkeypatch: pytest.MonkeyPatch, required_env: dict[str, str]
) -> None:
    for key in required_env:
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(ConfigError) as exc:
        get_settings(env_file=None)
    message = str(exc.value)
    assert "OPENAI_API_KEY" in message
    assert "JIRA_BASE_URL" in message
