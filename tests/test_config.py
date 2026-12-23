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


def test_fake_backend_needs_no_jira_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    # TICKETING_BACKEND=fake relaxes the Jira requirement so the app runs with no Jira
    # credentials, while the project key defaults so fake ids read naturally (SD-1).
    for key in ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN", "JIRA_PROJECT_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("TICKETING_BACKEND", "fake")

    settings = get_settings(env_file=None)

    assert settings.ticketing_backend == "fake"
    assert settings.jira_project_key == "SD"


def test_jira_backend_still_fails_fast_when_jira_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    # The default backend keeps its fail-fast contract: the fake escape hatch must not weaken it.
    for key in ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN", "JIRA_PROJECT_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("TICKETING_BACKEND", "jira")
    with pytest.raises(ConfigError) as exc:
        get_settings(env_file=None)
    assert "JIRA_BASE_URL" in str(exc.value)


def test_retriever_defaults_to_hybrid_and_can_be_set_to_dense(
    monkeypatch: pytest.MonkeyPatch, required_env: dict[str, str]
) -> None:
    for key, value in required_env.items():
        monkeypatch.setenv(key, value)
    assert get_settings(env_file=None).retriever == "hybrid"

    monkeypatch.setenv("RETRIEVER", "dense")
    assert get_settings(env_file=None).retriever == "dense"


def test_bm25_only_is_rejected_for_the_live_app(
    monkeypatch: pytest.MonkeyPatch, required_env: dict[str, str]
) -> None:
    # BM25 scores aren't on the 0-1 scale the answer/refuse cut-off needs (eval only).
    for key, value in required_env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("RETRIEVER", "sparse")
    with pytest.raises(ConfigError, match="RETRIEVER"):
        get_settings(env_file=None)


def test_openai_timeout_defaults_to_15_seconds_and_can_be_set(
    monkeypatch: pytest.MonkeyPatch, required_env: dict[str, str]
) -> None:
    for key, value in required_env.items():
        monkeypatch.setenv(key, value)
    assert get_settings(env_file=None).openai_timeout_seconds == 15.0

    monkeypatch.setenv("OPENAI_TIMEOUT_SECONDS", "30")
    assert get_settings(env_file=None).openai_timeout_seconds == 30.0


@pytest.mark.parametrize("value", ["0", "-5", "601"])
def test_an_unusable_openai_timeout_is_named(
    monkeypatch: pytest.MonkeyPatch, required_env: dict[str, str], value: str
) -> None:
    for key, val in required_env.items():
        monkeypatch.setenv(key, val)
    monkeypatch.setenv("OPENAI_TIMEOUT_SECONDS", value)
    with pytest.raises(ConfigError, match="OPENAI_TIMEOUT_SECONDS"):
        get_settings(env_file=None)
