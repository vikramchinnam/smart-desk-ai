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
    # ingest/ask must validate configuration before reaching for the network.
    monkeypatch.chdir(tmp_path)
    for key in required_env:
        monkeypatch.delenv(key, raising=False)
    code = main(command)
    assert code != 0
    assert "OPENAI_API_KEY" in capsys.readouterr().err
