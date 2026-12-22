"""Behavior of the Streamlit client — its pure helpers and the rendered app.

Most logic worth testing — citation rendering and the backend URL / POST contract — is
factored out of :func:`smartdesk.ui.streamlit_app.run` so it can be checked directly. The
``run`` function itself is exercised end-to-end with Streamlit's ``AppTest`` harness, which
executes the script without a browser.
"""

import json
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from smartdesk.agent.intents import Intent
from smartdesk.agent.trace import Component, TraceEvent
from smartdesk.models import Citation
from smartdesk.ui import streamlit_app
from smartdesk.ui.demo_prompts import DemoPrompt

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


class _FakeStream:
    """Stands in for ``httpx.stream(...)``: a context manager yielding NDJSON lines."""

    def __init__(self, lines: list[str]) -> None:
        self._lines = lines

    def __enter__(self) -> "_FakeStream":
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def raise_for_status(self) -> None:
        return None

    def iter_lines(self) -> Iterator[str]:
        yield from self._lines


def _ndjson(final: dict[str, object], events: list[dict[str, object]] | None = None) -> list[str]:
    lines = [json.dumps({"type": "event", "event": e}) for e in events or []]
    return [*lines, json.dumps({"type": "reply", **final})]


def _patch_stream(
    monkeypatch: pytest.MonkeyPatch, respond: Callable[[dict[str, object]], list[str]]
) -> list[tuple[str, dict[str, object]]]:
    """Route the client's streaming POSTs to ``respond(payload)``; returns the calls made."""
    calls: list[tuple[str, dict[str, object]]] = []

    def fake_stream(method: str, url: str, json: dict, timeout: float) -> _FakeStream:  # noqa: A002
        calls.append((url, json))
        return _FakeStream(respond(json))

    monkeypatch.setattr(streamlit_app.httpx, "stream", fake_stream)
    return calls


_ROUTE_EVENT = {
    "at": "2026-12-19T08:06:16",
    "component": "router",
    "action": "route",
    "detail": "answer",
    "ok": True,
}


def test_post_chat_stream_hands_over_each_event_and_returns_the_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    final = {"session_id": "s1", "reply": "hi", "citations": []}
    calls = _patch_stream(monkeypatch, lambda _payload: _ndjson(final, [_ROUTE_EVENT]))
    seen: list[TraceEvent] = []

    result = streamlit_app.post_chat_stream("http://localhost:8000", "hello", "s1", seen.append)

    assert result == final
    assert [(e.component, e.detail) for e in seen] == [("router", "answer")]
    assert calls == [
        ("http://localhost:8000/chat/stream", {"message": "hello", "session_id": "s1"})
    ]


def test_post_chat_stream_omits_session_id_when_none(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch_stream(monkeypatch, lambda _p: _ndjson({"session_id": "new", "reply": "hi"}))
    streamlit_app.post_chat_stream("http://localhost:8000", "hello", None, lambda _e: None)
    assert calls[0][1] == {"message": "hello"}  # no session_id key for a new session


def test_post_chat_stream_raises_on_an_error_line_or_a_missing_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_stream(monkeypatch, lambda _p: [json.dumps({"type": "error", "detail": "boom"})])
    with pytest.raises(streamlit_app.StreamError, match="boom"):
        streamlit_app.post_chat_stream("http://x", "hi", None, lambda _e: None)

    _patch_stream(monkeypatch, lambda _p: [json.dumps({"type": "event", "event": _ROUTE_EVENT})])
    with pytest.raises(streamlit_app.StreamError):
        streamlit_app.post_chat_stream("http://x", "hi", None, lambda _e: None)


def test_app_renders_greeting_on_first_load() -> None:
    at = AppTest.from_file(_APP, default_timeout=15).run()
    assert not at.exception
    rendered = " ".join(block.value for block in at.markdown)
    assert "SmartDesk" in rendered


def test_app_shows_a_graceful_error_when_the_backend_is_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unreachable(*_args: object, **_kwargs: object) -> _FakeStream:
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(streamlit_app.httpx, "stream", unreachable)
    at = AppTest.from_file(_APP, default_timeout=15).run()
    at.chat_input[0].set_value("how do I reset my password?").run()

    assert not at.exception  # a dead backend must not crash the UI
    rendered = " ".join(block.value for block in at.markdown)
    assert "can't reach SmartDesk right now" in rendered
    assert "connection refused" not in rendered and "http" not in rendered  # no internals
    # The trace ends in a failed step instead of going back to the previous turn's steps.
    assert [(s.name, s.ok) for s in at.session_state.steps] == [
        ("Your message", True),
        ("Reply", False),
    ]


def test_app_threads_session_id_and_renders_reply_with_sources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    final = {
        "session_id": "sess-1",
        "reply": "Install the VPN client.",
        "citations": [{"doc_id": "it-vpn", "title": "VPN Setup", "section": "Install"}],
    }
    # First turn mints a session; the client must echo it back on the second turn.
    stream_calls = _patch_stream(monkeypatch, lambda _p: _ndjson(final))
    at = AppTest.from_file(_APP, default_timeout=15).run()
    at.chat_input[0].set_value("how do I set up the VPN?").run()
    at.chat_input[0].set_value("thanks").run()

    assert not at.exception
    sent = [payload for _url, payload in stream_calls]
    # New session: no id yet. The search mode is the selector's default.
    assert sent[0] == {"message": "how do I set up the VPN?", "search_mode": "hybrid"}
    assert sent[1] == {"message": "thanks", "session_id": "sess-1", "search_mode": "hybrid"}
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

    turn = streamlit_app.AuditTurn(
        at=datetime(2026, 12, 19, 8, 6),
        message="<b>hi</b>",
        events=[_event("ticketing", "comment", "<script>")],
    )
    audit = streamlit_app.audit_html([turn])
    assert "<script>" not in audit
    assert "<b>hi</b>" not in audit


def test_app_fills_the_trace_and_audit_panels_from_the_backend_trace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = [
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
    ]
    final = {
        "session_id": "sess-1",
        "reply": "You have 1 ticket.",
        "citations": [],
        "email": "dana@novatech.example",
        "route": "status",
        "trace": events,
    }
    _patch_stream(monkeypatch, lambda _p: _ndjson(final, events))
    at = AppTest.from_file(_APP, default_timeout=15).run()
    at.chat_input[0].set_value("my tickets please, dana@novatech.example").run()

    assert not at.exception
    assert at.session_state.route == "status"
    assert [s.name for s in at.session_state.steps] == [
        "Your message",
        "SmartDesk router",
        "Ticketing",
        "Reply",
    ]
    (turn,) = at.session_state.audit  # one turn, holding both backend calls
    assert turn.message == "my tickets please, dana@novatech.example"
    assert len(turn.events) == 2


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


# -- friendlier trace and audit log ----------------------------------------------------------


def _turn(minute: int, message: str, *events: TraceEvent) -> streamlit_app.AuditTurn:
    return streamlit_app.AuditTurn(
        at=datetime(2026, 12, 19, 8, minute), message=message, events=list(events)
    )


def test_audit_log_scrolls_and_lists_the_newest_turn_first() -> None:
    older = _turn(1, "first question", _event("router", "route", "answer"))
    newer = _turn(
        2, "second question", _event("ticketing", "list", "tickets=1  on_behalf=a@x.example")
    )
    audit = streamlit_app.audit_html([older, newer])

    assert 'class="sd-audit-scroll"' in audit
    assert audit.index("second question") < audit.index("first question")
    assert audit.count("sd-audit-turn sd-latest") == 1  # only the newest turn is highlighted
    assert "2 calls · newest first" in audit


def test_audit_log_dims_keys_in_call_details() -> None:
    audit = streamlit_app.audit_html(
        [_turn(1, "q", _event("knowledge_base", "search", "hits=5  top=0.60"))]
    )
    assert '<span class="sd-k">hits=</span>5' in audit
    assert '<span class="sd-k">top=</span>0.60' in audit


def test_audit_log_truncates_long_messages() -> None:
    audit = streamlit_app.audit_html([_turn(1, "x" * 200, _event("router", "route", "answer"))])
    assert "x" * 200 not in audit
    assert "…" in audit


def test_trace_animates_steps_one_after_another_only_for_a_new_turn() -> None:
    steps = [streamlit_app.TraceStep("A", "a"), streamlit_app.TraceStep("B", "b")]
    fresh = streamlit_app.trace_html(steps, animate_from=0)
    assert fresh.count("sd-step sd-new") == 2
    assert "animation-delay:0.00s" in fresh and "animation-delay:0.15s" in fresh

    redraw = streamlit_app.trace_html(steps)
    assert "sd-new" not in redraw and "animation-delay" not in redraw


def test_trace_shows_a_working_state_while_the_agent_runs() -> None:
    pending = streamlit_app.trace_html([], pending=True)
    assert "sd-loading" in pending
    assert "sd-skel" not in pending and "sd-box" not in pending  # no empty boxes


def test_trace_animates_only_the_steps_that_just_arrived_and_shows_the_next_one_coming() -> None:
    steps = [streamlit_app.TraceStep("A", "a"), streamlit_app.TraceStep("B", "b")]
    live = streamlit_app.trace_html(steps, animate_from=1, pending=True)

    assert live.count("sd-step sd-new") == 1  # only B is new; A was already on screen
    assert live.index(">A<") < live.index("sd-new")
    assert live.index(">B<") < live.index("sd-loading")  # a loader under the last block
    assert "sd-skel" not in live  # ... not an empty box
    assert "Working on the next step…" in live


def test_trace_steps_in_progress_have_no_reply_step_yet() -> None:
    steps = streamlit_app.trace_steps([_event("router", "route", "answer")], [], final=False)
    assert [s.name for s in steps] == ["SmartDesk router"]


def test_app_streams_steps_into_the_trace_before_the_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    final = {
        "session_id": "s",
        "reply": "ok",
        "citations": [],
        "route": "answer",
        "trace": [_ROUTE_EVENT],
    }
    _patch_stream(monkeypatch, lambda _p: _ndjson(final, [_ROUTE_EVENT]))
    at = AppTest.from_file(_APP, default_timeout=15).run()
    at.chat_input[0].set_value("vpn?").run()

    assert not at.exception
    assert [s.name for s in at.session_state.steps] == ["Your message", "SmartDesk router", "Reply"]


def test_message_step_shows_the_message_at_once_and_truncates_it() -> None:
    step = streamlit_app.message_step("how do I set up the VPN?")
    assert (step.name, step.detail) == ("Your message", "“how do I set up the VPN?”")
    long = streamlit_app.message_step("x" * 200)
    assert long.detail.endswith("…”") and len(long.detail) < 80


# -- search mode selector ------------------------------------------------------------------


def _kb_event(detail: str) -> TraceEvent:
    return TraceEvent(
        at=datetime(2026, 12, 19, 8, 6), component="knowledge_base", action="search", detail=detail
    )


def test_post_chat_stream_sends_the_chosen_search_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch_stream(monkeypatch, lambda _p: _ndjson({"session_id": "s", "reply": "hi"}))
    streamlit_app.post_chat_stream(
        "http://localhost:8000", "hello", None, lambda _e: None, search_mode="bm25"
    )
    assert calls[0][1] == {"message": "hello", "search_mode": "bm25"}


def test_a_bm25_only_search_shows_one_keyword_box_with_dense_off() -> None:
    steps = streamlit_app.trace_steps([_kb_event("hits=5  top=0.61  mode=bm25")], [], final=False)
    assert [(s.name, s.detail) for s in steps] == [
        ("Knowledge base (BM25 only)", "5 passage(s) · top score 0.61 · dense off"),
    ]


def test_a_compare_search_adds_a_dense_vs_hybrid_box_listing_both_rankings() -> None:
    detail = (
        "hits=3  top=0.60  mode=compare  bm25_up=1  bm25_down=1  lift=day-one:2>1"
        "  drop=handbook:1>2  dense_top=handbook,day-one,faq  hybrid_top=day-one,handbook,payday"
    )
    steps = streamlit_app.trace_steps([_kb_event(detail)], [], final=False)

    assert [s.name for s in steps] == [
        "Knowledge base (dense)",
        "BM25 keyword match",
        "Dense vs hybrid",
    ]
    assert steps[2].detail == (
        "#1 differs: dense handbook → hybrid day-one · 2 of 3 documents in both\n"
        "Dense: handbook, day-one, faq\n"
        "Hybrid: day-one, handbook, payday"
    )


def test_a_compare_search_with_the_same_top_result_says_so() -> None:
    detail = "hits=2  top=0.70  mode=compare  bm25_up=0  bm25_down=0  dense_top=a,a  hybrid_top=a,a"
    steps = streamlit_app.trace_steps([_kb_event(detail)], [], final=False)
    assert steps[-1].detail.startswith("Same #1: a · 1 of 1 documents in both")


def test_app_sends_hybrid_by_default_and_the_mode_the_employee_picked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    final = {"session_id": "s", "reply": "ok", "citations": [], "route": "answer", "trace": []}
    calls = _patch_stream(monkeypatch, lambda _p: _ndjson(final))
    at = AppTest.from_file(_APP, default_timeout=15).run()
    at.chat_input[0].set_value("vpn?").run()
    at.session_state.search_mode = "compare"
    at.chat_input[0].set_value("vpn again?").run()

    assert not at.exception
    assert [c[1].get("search_mode") for c in calls] == ["hybrid", "compare"]


# -- graceful failure --------------------------------------------------------------------


def _status_error(code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "http://localhost:8000/chat/stream")
    return httpx.HTTPStatusError(
        f"{code}", request=request, response=httpx.Response(code, request=request)
    )


@pytest.mark.parametrize(
    ("exc", "phrase"),
    [
        (httpx.ConnectError("connection refused"), "can't reach SmartDesk right now"),
        (httpx.ReadTimeout("timed out"), "taking longer than usual"),
        (_status_error(500), "Something went wrong on my side"),
        (streamlit_app.StreamError("The turn failed unexpectedly."), "Something went wrong"),
        (_status_error(422), "couldn't process that message"),
        (_status_error(404), "Something went wrong on my side"),  # 404 left after a retry
    ],
)
def test_friendly_error_explains_each_failure_in_plain_words(exc: Exception, phrase: str) -> None:
    text = streamlit_app.friendly_error(exc)
    assert phrase in text
    assert "http" not in text.lower() and "404" not in text and "500" not in text
    assert "try again" in text.lower()


class _StatusStream(_FakeStream):
    """A streaming response that fails with ``code`` when its status is checked."""

    def __init__(self, code: int) -> None:
        super().__init__([])
        self._code = code

    def raise_for_status(self) -> None:
        raise _status_error(self._code)


def test_app_starts_a_new_session_when_the_old_one_has_expired(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, object]] = []

    def fake_stream(method: str, url: str, json: dict, timeout: float) -> _FakeStream:  # noqa: A002
        calls.append(json)
        if json.get("session_id") == "old":
            return _StatusStream(404)  # the backend restarted and forgot this session
        sid = "old" if len(calls) == 1 else "new"
        return _FakeStream(_ndjson({"session_id": sid, "reply": f"reply {len(calls)}"}))

    monkeypatch.setattr(streamlit_app.httpx, "stream", fake_stream)
    at = AppTest.from_file(_APP, default_timeout=15).run()
    at.chat_input[0].set_value("first").run()
    at.chat_input[0].set_value("second").run()

    assert not at.exception
    # The second message was resent once, without the expired session id.
    assert [(c["message"], c.get("session_id")) for c in calls] == [
        ("first", None),
        ("second", "old"),
        ("second", None),
    ]
    assert at.session_state.session_id == "new"
    last = at.session_state.messages[-1]["text"]
    assert last.startswith("reply 3") and "started a new one" in last


# -- "Try these" demo prompts --------------------------------------------------------------


def test_demo_caption_and_toast_name_the_mode_and_what_to_expect() -> None:
    switching = DemoPrompt(text="2FA", mode="compare", intent=Intent.ANSWER, note="Watch #1.")
    anywhere = DemoPrompt(text="hi", intent=Intent.ANSWER, note="Fixed reply.")

    assert streamlit_app.demo_caption(switching) == "**Switches to Compare** · Watch #1."
    assert streamlit_app.demo_caption(anywhere) == "**Any mode** · Fixed reply."
    assert streamlit_app.demo_toast(switching) == "Sent with Compare search. Watch #1."
    assert streamlit_app.demo_toast(anywhere) == "Sent. Fixed reply."


def test_clicking_a_demo_prompt_switches_the_search_mode_and_sends_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    final = {"session_id": "sess-1", "reply": "Set up MFA with NovaAuth.", "citations": []}
    stream_calls = _patch_stream(monkeypatch, lambda _p: _ndjson(final))
    at = AppTest.from_file(_APP, default_timeout=15).run()

    [demo] = [b for b in at.button if b.label == "2FA"]
    demo.click().run()

    assert not at.exception
    assert [payload for _url, payload in stream_calls] == [
        {"message": "2FA", "search_mode": "compare"}
    ]
    assert at.session_state.search_mode == "compare"  # the selector shows the mode used
    rendered = " ".join(block.value for block in at.markdown)
    assert "Set up MFA with NovaAuth." in rendered
