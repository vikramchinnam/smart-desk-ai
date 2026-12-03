"""Behavior of the CLI at the main(argv) seam."""

from pathlib import Path

import pytest

from smartdesk.agent.answer import REFUSAL, AskResult
from smartdesk.cli import main, render_answer
from smartdesk.models import Citation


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
    tmp_path: Path,
) -> None:
    # Run from a directory with no .env so configuration genuinely resolves as missing.
    monkeypatch.chdir(tmp_path)
    for key in required_env:
        monkeypatch.delenv(key, raising=False)
    code = main(["check"])
    assert code != 0
    assert "OPENAI_API_KEY" in capsys.readouterr().err


def test_render_answer_shows_answer_and_sources() -> None:
    result = AskResult(
        answered=True,
        answer="Reset it from the portal.",
        citations=[Citation(doc_id="it-password-reset", title="Password Reset", section="Reset")],
    )
    rendered = render_answer(result)
    assert "Reset it from the portal." in rendered
    assert "Password Reset" in rendered
    assert "Reset" in rendered
    assert "it-password-reset" in rendered


def test_render_answer_refusal_has_no_sources_section() -> None:
    rendered = render_answer(AskResult(answered=False, answer=REFUSAL, citations=[]))
    assert rendered == REFUSAL
    assert "Sources" not in rendered


def test_eval_without_subcommand_prints_usage_and_exits_nonzero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = main(["eval"])
    assert code != 0
    err = capsys.readouterr().err
    assert "retrieval" in err and "threshold" in err


@pytest.mark.parametrize(
    "command",
    [
        ["ingest"],
        ["ask", "how do I reset my password"],
        ["escalate", "--email", "d@n.example", "--summary", "s", "--description", "d"],
        ["status", "--email", "d@n.example"],
        ["eval", "retrieval"],
        ["eval", "threshold"],
    ],
)
def test_commands_fail_fast_without_config(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    required_env: dict[str, str],
    tmp_path: Path,
    command: list[str],
) -> None:
    # ingest/ask/escalate/status must validate configuration before reaching for the network.
    monkeypatch.chdir(tmp_path)
    for key in required_env:
        monkeypatch.delenv(key, raising=False)
    code = main(command)
    assert code != 0
    assert "OPENAI_API_KEY" in capsys.readouterr().err


def test_escalate_without_confirmation_creates_nothing(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    required_env: dict[str, str],
    tmp_path: Path,
) -> None:
    # No TTY in the test → input() raises EOFError → treated as "no". The Jira adapter is
    # never asked to create, so no network call is attempted and the command exits clean.
    monkeypatch.chdir(tmp_path)
    for key, value in required_env.items():
        monkeypatch.setenv(key, value)
    code = main(
        ["escalate", "--email", "dana@novatech.example", "--summary", "VPN", "--description", "d"]
    )
    assert code == 0
    assert "Cancelled" in capsys.readouterr().out


def test_escalate_rejects_an_invalid_email_before_touching_jira(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    required_env: dict[str, str],
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    for key, value in required_env.items():
        monkeypatch.setenv(key, value)
    code = main(
        ["escalate", "--email", "not-an-email", "--summary", "s", "--description", "d"]
    )
    assert code != 0
    assert "Invalid ticket" in capsys.readouterr().err
