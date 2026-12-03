"""Behavior of the Streamlit client — its pure helpers and the rendered app.

Most logic worth testing — citation rendering and the backend URL / POST contract — is
factored out of :func:`smartdesk.ui.streamlit_app.run` so it can be checked directly. The
``run`` function itself is exercised end-to-end with Streamlit's ``AppTest`` harness, which
executes the script without a browser.
"""

from pathlib import Path

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from smartdesk.models import Citation
from smartdesk.ui import streamlit_app

_APP = str(Path(streamlit_app.__file__))


def test_citations_markdown_empty_when_no_citations() -> None:
    assert streamlit_app.citations_markdown([]) == ""


def test_citations_markdown_renders_title_section_and_doc_id() -> None:
    md = streamlit_app.citations_markdown(
        [Citation(doc_id="it-vpn", title="VPN Setup", section="Install")]
    )
    assert "VPN Setup" in md
    assert "Install" in md
    assert "it-vpn" in md


def test_citations_markdown_omits_section_separator_when_absent() -> None:
    md = streamlit_app.citations_markdown([Citation(doc_id="hr-pto", title="Time Off")])
    assert "Time Off" in md
    assert "›" not in md  # no section -> no separator


def test_api_url_defaults_to_localhost(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SMARTDESK_API_URL", raising=False)
    assert streamlit_app.api_url() == "http://localhost:8000"


def test_api_url_honours_env_and_strips_trailing_slash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SMARTDESK_API_URL", "https://smartdesk.example/")
    assert streamlit_app.api_url() == "https://smartdesk.example"


def test_post_chat_posts_message_and_session_and_returns_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def fake_post(url: str, json: dict, timeout: float) -> httpx.Response:  # noqa: A002
        captured["url"] = url
        captured["payload"] = json
        return httpx.Response(
            200,
            json={"session_id": "s1", "reply": "hi", "citations": []},
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(streamlit_app.httpx, "post", fake_post)
    result = streamlit_app.post_chat("http://localhost:8000", "hello", "s1")

    assert result == {"session_id": "s1", "reply": "hi", "citations": []}
    assert captured["payload"] == {"message": "hello", "session_id": "s1"}
    assert captured["url"] == "http://localhost:8000/chat"


def test_post_chat_omits_session_id_when_none(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_post(url: str, json: dict, timeout: float) -> httpx.Response:  # noqa: A002
        captured["payload"] = json
        return httpx.Response(
            200,
            json={"session_id": "new", "reply": "hi", "citations": []},
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(streamlit_app.httpx, "post", fake_post)
    streamlit_app.post_chat("http://localhost:8000", "hello", None)
    assert captured["payload"] == {"message": "hello"}  # no session_id key for a new session


def test_app_renders_greeting_on_first_load() -> None:
    at = AppTest.from_file(_APP, default_timeout=15).run()
    assert not at.exception
    rendered = " ".join(block.value for block in at.markdown)
    assert "SmartDesk" in rendered


def test_app_shows_a_graceful_error_when_the_backend_is_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unreachable(*_args: object, **_kwargs: object) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(streamlit_app.httpx, "post", unreachable)
    at = AppTest.from_file(_APP, default_timeout=15).run()
    at.chat_input[0].set_value("how do I reset my password?").run()

    assert not at.exception  # a dead backend must not crash the UI
    rendered = " ".join(block.value for block in at.markdown)
    assert "couldn't reach the backend" in rendered


def test_app_threads_session_id_and_renders_reply_with_sources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, object]] = []

    def fake_post(url: str, json: dict, timeout: float) -> httpx.Response:  # noqa: A002
        calls.append(json)
        # First turn mints a session; the client must echo it back on the second turn.
        return httpx.Response(
            200,
            json={
                "session_id": "sess-1",
                "reply": "Install the VPN client.",
                "citations": [{"doc_id": "it-vpn", "title": "VPN Setup", "section": "Install"}],
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(streamlit_app.httpx, "post", fake_post)
    at = AppTest.from_file(_APP, default_timeout=15).run()
    at.chat_input[0].set_value("how do I set up the VPN?").run()
    at.chat_input[0].set_value("thanks").run()

    assert not at.exception
    assert calls[0] == {"message": "how do I set up the VPN?"}  # new session: no id yet
    assert calls[1] == {"message": "thanks", "session_id": "sess-1"}  # id threaded back
    rendered = " ".join(block.value for block in at.markdown)
    assert "Install the VPN client." in rendered
    assert "VPN Setup" in rendered  # citation surfaced in the Sources block
