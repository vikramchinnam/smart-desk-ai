"""Behavior of the CLI at the main(argv) seam."""

import pytest

from smartdesk.cli import main


def test_no_args_prints_help_and_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    code = main([])
    out = capsys.readouterr().out
    assert code == 0
    assert "smartdesk" in out.lower()


def test_check_exits_zero_when_config_valid(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    required_env: dict[str, str],
) -> None:
    for key, value in required_env.items():
        monkeypatch.setenv(key, value)
    code = main(["check"])
    assert code == 0
    assert "ok" in capsys.readouterr().out.lower()


def test_check_reports_missing_key_and_exits_nonzero(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    required_env: dict[str, str],
) -> None:
    for key in required_env:
        monkeypatch.delenv(key, raising=False)
    code = main(["check"])
    assert code != 0
    assert "OPENAI_API_KEY" in capsys.readouterr().err
