"""Behavior of the CLI at the main(argv) seam."""

import pytest

from smartdesk.cli import main

REQUIRED_ENV = {
    "OPENAI_API_KEY": "sk-test",
    "JIRA_BASE_URL": "https://novatech.atlassian.net",
    "JIRA_EMAIL": "admin@novatech.example",
    "JIRA_API_TOKEN": "token-123",
    "JIRA_PROJECT_KEY": "SD",
}


def test_no_args_prints_help_and_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    code = main([])
    out = capsys.readouterr().out
    assert code == 0
    assert "smartdesk" in out.lower()


def test_check_exits_zero_when_config_valid(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for key, value in REQUIRED_ENV.items():
        monkeypatch.setenv(key, value)
    code = main(["check"])
    assert code == 0
    assert "ok" in capsys.readouterr().out.lower()


def test_check_reports_missing_key_and_exits_nonzero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for key in REQUIRED_ENV:
        monkeypatch.delenv(key, raising=False)
    code = main(["check"])
    assert code != 0
    assert "OPENAI_API_KEY" in capsys.readouterr().err
