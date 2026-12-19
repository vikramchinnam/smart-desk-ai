"""Behavior of the Streamlit client — its pure helpers and the rendered app.

Most logic worth testing — citation rendering and the backend URL / POST contract — is
factored out of :func:`smartdesk.ui.streamlit_app.run` so it can be checked directly. The
``run`` function itself is exercised end-to-end with Streamlit's ``AppTest`` harness, which
executes the script without a browser.
"""

from datetime import datetime
from pathlib import Path

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from smartdesk.agent.trace import Component, TraceEvent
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


# -- console layout: header, live trace, audit log --------------------------------------


def _event(component: Component, action: str, detail: str, *, ok: bool = True) -> TraceEvent:
    at = datetime(2026, 12, 19, 8, 6, 16)
    return TraceEvent(at=at, component=component, action=action, detail=detail, ok=ok)


def test_flow_label_names_the_flow_and_is_ready_before_the_first_turn() -> None:
    assert streamlit_app.flow_label(None) == "Ready"
    assert streamlit_app.flow_label("confirm") == "Escalation"
    assert streamlit_app.flow_label("select") == "Ticket status"


def test_trace_steps_describe_a_grounded_answer_turn() -> None:
    trace = [
        _event("assistant_model", "classify", "intent=answer"),
        _event("router", "route", "answer"),
        _event("knowledge_base", "search", "hits=3  top=0.82"),
        _event("assistant_model", "generate", "passages=3"),
    ]
    steps = streamlit_app.trace_steps(trace, [Citation(doc_id="it-vpn", title="VPN Setup")])

    assert [s.name for s in steps] == [
        "Intent classifier",
        "SmartDesk router",
        "Knowledge base",
        "Answer model",
        "Reply",
    ]
    assert steps[2].detail == "3 passage(s) · top score 0.82"
    assert steps[-1].detail == "Grounded answer · 1 source(s)"
    assert steps[1].routing and not steps[2].routing  # deciders are drawn dashed


def test_trace_steps_show_who_a_ticket_was_created_for_and_mark_outages() -> None:
    created = streamlit_app.trace_steps(
        [_event("ticketing", "create", "SD-4  on_behalf=dana@novatech.example")], []
    )
    assert created[0].detail == "Created SD-4, as dana@novatech.example"

    down = streamlit_app.trace_steps(
        [_event("ticketing", "create", "unavailable  on_behalf=dana@x.example", ok=False)], []
    )
    assert not down[0].ok
    assert down[-1].detail.startswith("Degraded")


def test_trace_steps_flag_a_knowledge_base_miss() -> None:
    steps = streamlit_app.trace_steps([_event("knowledge_base", "search", "hits=0")], [])
    assert steps[0].detail == "No matching passages"
    assert steps[-1].detail == "Not in the knowledge base: ticket offered"


def test_audit_rows_are_timestamped_and_mark_failures() -> None:
    rows = streamlit_app.audit_rows(
        [
            _event("ticketing", "list", "tickets=2  on_behalf=dana@x.example"),
            _event("assistant_model", "generate", "unavailable", ok=False),
        ]
    )
    assert rows == [
        ("08:06:16", "tickets", "list", "tickets=2  on_behalf=dana@x.example"),
        ("08:06:16", "model", "generate!", "unavailable"),
    ]


def test_initials_from_email() -> None:
    assert streamlit_app.initials("dana.lee@novatech.example") == "DL"
    assert streamlit_app.initials("sam@novatech.example") == "SA"
    assert streamlit_app.initials(None) == "?"


def test_header_and_cards_escape_untrusted_text() -> None:
    header = streamlit_app.header_html(
        datetime(2026, 12, 19, 8, 6), "answer", datetime(2026, 12, 19, 8, 5), "<b>x</b>@y.example"
    )
    assert "8:05 AM · Knowledge answer" in header
    assert "Sat, Dec 19 · 8:06 AM" in header
    assert "<b>x</b>" not in header

    audit = streamlit_app.audit_html([_event("ticketing", "comment", "<script>")])
    assert "<script>" not in audit


def test_app_fills_the_trace_and_audit_panels_from_the_backend_trace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_post(url: str, json: dict, timeout: float) -> httpx.Response:  # noqa: A002
        return httpx.Response(
            200,
            json={
                "session_id": "sess-1",
                "reply": "You have 1 ticket.",
                "citations": [],
                "email": "dana@novatech.example",
                "route": "status",
                "trace": [
                    {
                        "at": "2026-12-19T08:06:16",
                        "component": "router",
                        "action": "route",
                        "detail": "status",
                        "ok": True,
                    },
                    {
                        "at": "2026-12-19T08:06:17",
                        "component": "ticketing",
                        "action": "list",
                        "detail": "tickets=1  on_behalf=dana@novatech.example",
                        "ok": True,
                    },
                ],
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(streamlit_app.httpx, "post", fake_post)
    at = AppTest.from_file(_APP, default_timeout=15).run()
    at.chat_input[0].set_value("my tickets please, dana@novatech.example").run()

    assert not at.exception
    assert at.session_state.route == "status"
    assert [s.name for s in at.session_state.steps] == ["SmartDesk router", "Ticketing", "Reply"]
    assert len(at.session_state.audit) == 2


def test_as_markdown_keeps_single_line_breaks() -> None:
    assert streamlit_app.as_markdown("Reporter: a\nSummary: b") == "Reporter: a  \nSummary: b"


def test_trace_steps_show_a_refused_ticket_reply_as_refused() -> None:
    steps = streamlit_app.trace_steps(
        [_event("ticketing", "comment", "SD-1 refused  on_behalf=a@x.example")], []
    )
    assert steps[0].detail == "Reply to SD-1 refused, as a@x.example"


def test_trace_steps_show_bm25_as_its_own_step_in_hybrid_mode() -> None:
    detail = (
        "hits=3  top=0.56  mode=hybrid  bm25_up=1  bm25_down=1"
        "  lift=it-vpn-setup:3>1  drop=it-password-reset:1>3"
    )
    steps = streamlit_app.trace_steps([_event("knowledge_base", "search", detail)], [])
    assert [s.name for s in steps[:2]] == ["Knowledge base (dense)", "BM25 keyword match"]
    assert steps[0].detail == "3 passage(s) · top score 0.56"
    assert steps[1].detail == "Raised it-vpn-setup 3→1 · lowered it-password-reset 1→3"


def test_trace_steps_say_when_bm25_kept_the_dense_order() -> None:
    detail = "hits=2  top=0.50  mode=hybrid  bm25_up=0  bm25_down=0"
    steps = streamlit_app.trace_steps([_event("knowledge_base", "search", detail)], [])
    assert steps[1].detail == "Kept the dense order"


def test_trace_steps_label_a_dense_only_search() -> None:
    steps = streamlit_app.trace_steps(
        [_event("knowledge_base", "search", "hits=1  top=0.50  mode=dense")], []
    )
    assert steps[0].name == "Knowledge base (dense only)"
    assert steps[0].detail == "1 passage(s) · top score 0.50 · BM25 off"
    assert steps[1].name == "Reply"


def test_trace_steps_count_bm25_moves_when_several_results_moved() -> None:
    detail = "hits=5  top=0.56  mode=hybrid  bm25_up=3  bm25_down=0  lift=hr-conduct:13>5"
    steps = streamlit_app.trace_steps([_event("knowledge_base", "search", detail)], [])
    assert steps[1].detail == "Raised 3 (most: hr-conduct 13→5)"
