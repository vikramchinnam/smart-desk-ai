"""Behavior of the CLI at the main(argv) seam."""

from pathlib import Path

import pytest

from smartdesk.agent.answer import REFUSAL, AskResult
from smartdesk.agent.conversation import Reply
from smartdesk.cli import main, render_answer, render_reply
from smartdesk.models import Citation
from smartdesk.resilience import ServiceError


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


def test_render_reply_shows_text_and_sources() -> None:
    reply = Reply(
        text="Install the client.",
        citations=[Citation(doc_id="it-vpn", title="VPN Setup", section="Install")],
    )
    rendered = render_reply(reply)
    assert "Install the client." in rendered
    assert "VPN Setup" in rendered and "it-vpn" in rendered


def test_render_reply_without_citations_has_no_sources_section() -> None:
    rendered = render_reply(Reply(text="Hello!", citations=[]))
    assert rendered == "Hello!"
    assert "Sources" not in rendered


class _FakeConversation:
    """A stand-in conversation: echoes each message so the loop is observable offline."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    def send(self, message: str) -> Reply:
        self.sent.append(message)
        return Reply(text=f"echo: {message}", citations=[])


def test_chat_loops_over_input_and_exits_on_quit(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    required_env: dict[str, str],
) -> None:
    for key, value in required_env.items():
        monkeypatch.setenv(key, value)
    fake = _FakeConversation()
    # Avoid building real adapters (no network / no index); the loop is what's under test.
    monkeypatch.setattr("smartdesk.cli._build_conversation", lambda settings: fake)
    replies = iter(["how do I reset my password?", "", "quit"])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(replies))

    code = main(["chat"])

    assert code == 0
    assert fake.sent == ["how do I reset my password?"]  # blank skipped, quit ends the loop
    out = capsys.readouterr().out
    assert "echo: how do I reset my password?" in out
    assert "Goodbye." in out


def test_chat_exits_cleanly_on_eof(
    monkeypatch: pytest.MonkeyPatch,
    required_env: dict[str, str],
) -> None:
    for key, value in required_env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr("smartdesk.cli._build_conversation", lambda settings: _FakeConversation())

    def _raise_eof(_prompt: str) -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", _raise_eof)
    assert main(["chat"]) == 0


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
        ["chat"],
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


def test_backend_outage_degrades_politely_and_exits_nonzero(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    required_env: dict[str, str],
) -> None:
    # A backend that stays unreachable raises ServiceError; the CLI prints the polite
    # message and exits non-zero rather than dumping a traceback (spec §10).
    for key, value in required_env.items():
        monkeypatch.setenv(key, value)

    def _down(settings: object, question: str) -> int:
        raise ServiceError(
            "The assistant service is unavailable; please try again.", service="assistant"
        )

    monkeypatch.setattr("smartdesk.cli._ask", _down)
    code = main(["ask", "how do I reset my password"])
    assert code == 1
    assert "unavailable" in capsys.readouterr().err.lower()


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
