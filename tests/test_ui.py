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
from smartdesk.models import Citation, Ticket
from smartdesk.ui import streamlit_app
from smartdesk.ui.demo_prompts import DemoPrompt

_APP = str(Path(streamlit_app.__file__))

_STATS = {"ttl_seconds": 3600, "max_sessions": 500, "active": 2, "expired": 0, "evicted": 0}


class _JsonResponse:
    """Stands in for an ``httpx.Response`` with a JSON body."""

    def __init__(self, body: dict[str, object]) -> None:
        self._body = body

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, object]:
        return self._body


@pytest.fixture(autouse=True)
def _session_stats(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The drills panel reads ``GET /sessions``; answer it here so no test reaches a backend."""
    calls: list[str] = []

    def fake_get(url: str, timeout: float) -> _JsonResponse:
        calls.append(url)
        return _JsonResponse(dict(_STATS))

    monkeypatch.setattr(streamlit_app.httpx, "get", fake_get)
    return calls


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
    assert [s.name for s in steps[:2]] == ["Knowledge base (dense)", "BM25 + RRF fusion"]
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
        "BM25 + RRF fusion",
        "Dense vs hybrid",
    ]
    assert steps[2].detail == "BM25 changed the top result · 2 of 3 documents in both lists"
    assert steps[2].ranking == (
        streamlit_app.RankRow(1, "handbook", "day-one", "up 1"),
        streamlit_app.RankRow(2, "day-one", "handbook", "down 1"),
        streamlit_app.RankRow(3, "faq", "payday", "new", dense_kept=False),
    )
    page = streamlit_app.trace_html(steps)
    assert "Dense alone" in page and "▲ 1" in page and "▼ 1" in page and "★ new" in page
    assert 'class="sd-rank-gone"' in page  # faq: dense had it, the hybrid dropped it


def test_a_compare_search_with_the_same_top_result_says_so() -> None:
    detail = "hits=2  top=0.70  mode=compare  bm25_up=0  bm25_down=0  dense_top=a,a  hybrid_top=a,a"
    steps = streamlit_app.trace_steps([_kb_event(detail)], [], final=False)
    assert steps[-1].detail == "Both put a first · 1 of 1 documents in both lists"
    assert steps[-1].ranking == (streamlit_app.RankRow(1, "a", "a", "same"),)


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


def _status_error(code: int, headers: dict[str, str] | None = None) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "http://localhost:8000/chat/stream")
    response = httpx.Response(code, request=request, headers=headers)
    return httpx.HTTPStatusError(f"{code}", request=request, response=response)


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

    def __init__(self, code: int, headers: dict[str, str] | None = None) -> None:
        super().__init__([])
        self._code = code
        self._headers = headers

    def raise_for_status(self) -> None:
        raise _status_error(self._code, self._headers)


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


@pytest.mark.parametrize(
    ("header", "phrase", "step"),
    [
        ("expired", "expired after being idle", "idle past the time-to-live"),
        ("evicted", "closed to make room", "session limit reached"),
        (None, "had ended", "backend restarted"),
    ],
)
def test_app_says_why_the_old_session_ended(
    monkeypatch: pytest.MonkeyPatch, header: str | None, phrase: str, step: str
) -> None:
    calls: list[dict[str, object]] = []

    def fake_stream(method: str, url: str, json: dict, timeout: float) -> _FakeStream:  # noqa: A002
        calls.append(json)
        if json.get("session_id") == "old":
            return _StatusStream(404, {"X-Session-Ended": header} if header else None)
        sid = "old" if len(calls) == 1 else "new"
        return _FakeStream(_ndjson({"session_id": sid, "reply": f"reply {len(calls)}"}))

    monkeypatch.setattr(streamlit_app.httpx, "stream", fake_stream)
    at = AppTest.from_file(_APP, default_timeout=15).run()
    at.chat_input[0].set_value("first").run()
    at.chat_input[0].set_value("second").run()

    assert not at.exception
    assert phrase in at.session_state.messages[-1]["text"]
    assert any(s.name == "Session" and step in s.detail for s in at.session_state.steps)


def test_session_end_reason_falls_back_to_unknown() -> None:
    odd = _status_error(404, {"X-Session-Ended": "something-new"})
    assert streamlit_app.session_end_reason(odd) == "unknown"
    assert streamlit_app.session_end_reason(_status_error(404)) == "unknown"


# -- session limits (Resilience drills) ----------------------------------------------------


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(0, "never"), (45, "45 s"), (120, "2 min"), (3600, "1 h"), (5430, "1 h 30 min 30 s")],
)
def test_duration_text(seconds: int, text: str) -> None:
    assert streamlit_app.duration_text(seconds) == text


def test_drills_panel_shows_the_session_limits(_session_stats: list[str]) -> None:
    at = AppTest.from_file(_APP, default_timeout=15).run()

    assert not at.exception
    assert _session_stats == ["http://localhost:8000/sessions"]
    assert any("2** of 500 sessions live" in m.value for m in at.markdown)
    assert at.number_input(key="session_ttl_input").value == 3600
    assert at.number_input(key="session_cap_input").value == 500
    at.run()  # read once, not on every rerun
    assert len(_session_stats) == 1


def test_apply_limits_posts_them_and_reports_in_the_trace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    posted: list[tuple[str, dict[str, object]]] = []

    def fake_post(url: str, json: dict, timeout: float) -> _JsonResponse:  # noqa: A002
        posted.append((url, json))
        return _JsonResponse({**_STATS, **json, "active": 1, "evicted": 1})

    monkeypatch.setattr(streamlit_app.httpx, "post", fake_post)
    at = AppTest.from_file(_APP, default_timeout=15).run()
    at.number_input(key="session_ttl_input").set_value(30)
    at.number_input(key="session_cap_input").set_value(1)
    at.button(key="session_apply").click().run()

    assert not at.exception
    assert posted == [
        ("http://localhost:8000/sessions/limits", {"ttl_seconds": 30, "max_sessions": 1})
    ]
    assert at.session_state.session_stats["max_sessions"] == 1
    detail = at.session_state.steps[-1].detail
    assert "Idle expiry 30 s, at most 1 live" in detail and "1 closed for room" in detail


def test_drills_panel_survives_an_unreachable_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    def unreachable(url: str, timeout: float) -> _JsonResponse:
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(streamlit_app.httpx, "get", unreachable)
    at = AppTest.from_file(_APP, default_timeout=15).run()

    assert not at.exception
    assert any("Couldn't read the session limits" in c.value for c in at.caption)


# -- "Try these" demo prompts --------------------------------------------------------------


def test_demo_caption_and_toast_name_the_mode_and_what_to_expect() -> None:
    switching = DemoPrompt(text="2FA", mode="compare", intent=Intent.ANSWER, note="Watch #1.")
    anywhere = DemoPrompt(text="hi", intent=Intent.ANSWER, note="Fixed reply.")

    assert streamlit_app.demo_caption(switching) == "**Switches to Compare** · Watch #1."
    assert streamlit_app.demo_caption(anywhere) == "**Any mode** · Fixed reply."
    assert streamlit_app.demo_toast(switching) == "Sent with Compare search. Watch #1."
    assert streamlit_app.demo_toast(anywhere) == "Sent. Fixed reply."


def test_demo_chips_show_which_modes_answer_and_which_find_no_match() -> None:
    prompt = DemoPrompt.model_validate(
        {
            "text": "what if I disagree with my score?",
            "mode": "bm25",
            "intent": "answer",
            "note": "BM25 misses.",
            "expect": {
                "dense": {"answered": True, "doc": "hr-performance-review"},
                "bm25": {"answered": False},
            },
        }
    )

    chips = streamlit_app.demo_chips_html(prompt)

    assert "sd-chip sd-chip-hit" in chips and "Dense ✓ answers" in chips
    assert 'class="sd-chip sd-chip-miss sd-chip-sent"' in chips  # sent with BM25, which misses
    assert "BM25 ✗ no match" in chips
    assert "Hybrid" not in chips  # nothing recorded for hybrid


def test_demo_chips_flag_a_mode_that_answers_from_another_document() -> None:
    prompt = DemoPrompt.model_validate(
        {
            "text": "lost my authenticator",
            "mode": "compare",
            "intent": "answer",
            "note": "BM25 picks the FAQ.",
            "expect": {
                "dense": {"answered": True, "doc": "it-mfa-setup"},
                "bm25": {"answered": True, "doc": "it-support-faq"},
                "hybrid": {"answered": True, "doc": "it-mfa-setup"},
            },
        }
    )

    chips = streamlit_app.demo_chips_html(prompt)

    assert "BM25 ≈ other doc" in chips and 'title="BM25: it-support-faq"' in chips
    assert chips.count("sd-chip-sent") == 2  # Compare sends hybrid and shows dense beside it


def test_demo_chips_are_empty_without_recorded_expectations() -> None:
    prompt = DemoPrompt(text="My monitor flickers", intent=Intent.ESCALATE, note="Ticket.")

    assert streamlit_app.demo_chips_html(prompt) == ""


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


def test_trace_steps_show_a_cache_hit_and_a_reused_refusal() -> None:
    hit = streamlit_app.trace_steps(
        [_event("cache", "hit", "stored=16:05:09  mode=hybrid  answered=yes")],
        [Citation(doc_id="it-password-reset", title="Password Reset")],
    )
    assert hit[0].name == "Answer cache"
    assert hit[0].detail == "Reused the answer saved at 16:05:09 · no search, no model call"
    assert hit[-1].detail == "Grounded answer · 1 source(s)"

    refusal = streamlit_app.trace_steps(
        [_event("cache", "hit", "stored=16:05:09  mode=hybrid  answered=no")], []
    )
    assert refusal[0].detail.startswith("Reused the refusal")
    assert refusal[-1].detail == "Not in the knowledge base: ticket offered"


def test_a_trace_event_of_an_unknown_kind_is_skipped_not_fatal() -> None:
    known = {
        "at": "2026-12-22T12:00:00",
        "component": "router",
        "action": "route",
        "detail": "answer",
        "ok": True,
    }
    assert streamlit_app.parse_event(known) is not None
    assert streamlit_app.parse_event({**known, "component": "something_new"}) is None


def test_a_skipped_cache_says_why_and_a_cached_reply_is_marked_in_the_chat() -> None:
    skipped = streamlit_app.trace_steps(
        [_event("cache", "skip", "reason=email  mode=hybrid")], [], final=False
    )
    assert skipped[0].detail.startswith("Not used: messages with an email address")

    compare_hit = [_event("cache", "hit", "stored=16:05:09  mode=compare  answered=yes")]
    assert (
        "searched only for the comparison" in streamlit_app.trace_steps(compare_hit, [])[0].detail
    )
    assert "fresh search" in (streamlit_app.cache_note(compare_hit) or "")

    hit = [_event("cache", "hit", "stored=16:05:09  mode=hybrid  answered=yes")]
    assert streamlit_app.cache_note(hit) == (
        "_⚡ From the answer cache (saved at 16:05:09): no search, no model call._"
    )
    assert streamlit_app.cache_note(skipped and []) is None


def test_form_helpers_show_why_and_send_not_set_as_empty() -> None:
    reasons = {"priority": "can't work"}
    assert streamlit_app.suggestion_caption("priority", "High", reasons) == (
        "Suggested High: can't work"
    )
    assert streamlit_app.suggestion_caption("category", None, reasons).startswith("Not inferred")
    assert streamlit_app.form_fields(" S ", " D ", "Not set", "Low") == {
        "summary": "S",
        "description": "D",
        "category": None,
        "priority": "Low",
    }
    assert streamlit_app.ticket_form_from({"reply": "x"}, 1) is None


def test_a_drafted_ticket_shows_as_a_form_and_create_posts_the_edits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    draft = {
        "email": "arjun.mehta@novatech.example",
        "summary": "Monitor flickering",
        "description": "The employee's monitor flickers.",
        "category": "IT",
        "priority": "Medium",
    }
    final = {
        "session_id": "sess-1",
        "reply": "I'll raise this support ticket: ...",
        "citations": [],
        "ticket_draft": draft,
        "draft_reasons": {"category": "hardware fault"},
    }
    _patch_stream(monkeypatch, lambda _p: _ndjson(final))
    posted: list[dict[str, object]] = []

    class _Resp:
        def raise_for_status(self) -> None: ...

        def json(self) -> dict[str, object]:
            return {"session_id": "sess-1", "reply": "Done — I've created ticket SD-14."}

    def fake_post(url: str, json: dict[str, object], timeout: float) -> _Resp:  # noqa: A002
        posted.append({"url": url, **json})
        return _Resp()

    monkeypatch.setattr(streamlit_app.httpx, "post", fake_post)
    at = AppTest.from_file(_APP, default_timeout=15).run()
    at.chat_input[0].set_value("my monitor flickers, raise a ticket").run()

    assert not at.exception
    assert at.text_input(key="ticket_1_summary").value == "Monitor flickering"
    assert at.selectbox(key="ticket_1_priority").value == "Medium"
    assert any("Suggested IT: hardware fault" in c.value for c in at.caption)
    rendered = " ".join(block.value for block in at.markdown)
    assert "nothing is created until you press" in rendered  # the text draft is replaced

    at.selectbox(key="ticket_1_priority").set_value("High")
    at.text_area(key="ticket_1_description").input("Flickers on the dock since Monday.")
    [create] = [b for b in at.button if b.label == "Create ticket"]
    create.click().run()

    assert not at.exception
    assert posted == [
        {
            "url": "http://localhost:8000/chat/ticket",
            "session_id": "sess-1",
            "action": "create",
            "fields": {
                "summary": "Monitor flickering",
                "description": "Flickers on the dock since Monday.",
                "category": "IT",
                "priority": "High",
            },
            "simulate_outage": None,
        }
    ]
    assert "Done — I've created ticket SD-14." in " ".join(b.value for b in at.markdown)
    msgs = at.session_state.messages
    # The form stays where it was, collapsed to what was sent; the result is on the lines below.
    [anchor] = [i for i, m in enumerate(msgs) if m.get("widget")]
    assert msgs[anchor]["widget"]["kind"] == "done"
    assert msgs[anchor]["widget"]["outcome"] == "Created SD-14"
    assert [m["text"] for m in msgs[anchor + 1 :]] == [
        "Create ticket: Monitor flickering",
        "Done — I've created ticket SD-14.",
    ]


def test_trace_names_the_ticket_drafter_and_the_form_confirmation() -> None:
    steps = streamlit_app.trace_steps(
        [
            _event("router", "route", "confirm  via=form"),
            _event("assistant_model", "draft", "category=IT  priority=High  summary_chars=43"),
        ],
        [],
        final=False,
    )
    assert steps[0].detail == "Ticket form submitted: your click is the confirmation"
    assert (steps[1].name, steps[1].detail) == (
        "Ticket drafter",
        "Wrote the summary and description · IT issue · High priority",
    )
    fallback = streamlit_app.trace_steps(
        [_event("assistant_model", "draft", "unavailable  fallback=plain")], [], final=False
    )
    assert fallback[0].detail.startswith("Unavailable")


def _ticket(id_: str, status: str = "Open", comments: list[str] | None = None) -> dict:
    return {
        "id": id_,
        "status": status,
        "summary": f"Summary of {id_}",
        "url": f"https://jira.example/browse/{id_}",
        "comments": comments or [],
        "category": "IT",
        "priority": "High",
    }


def _patch_post(
    monkeypatch: pytest.MonkeyPatch, respond: Callable[[str, dict], dict]
) -> list[tuple[str, dict]]:
    calls: list[tuple[str, dict]] = []

    class _Resp:
        def __init__(self, body: dict) -> None:
            self._body = body

        def raise_for_status(self) -> None: ...

        def json(self) -> dict:
            return self._body

    def fake_post(url: str, json: dict | None = None, timeout: float = 0) -> _Resp:  # noqa: A002
        calls.append((url, json))
        return _Resp(respond(url, json))

    monkeypatch.setattr(streamlit_app.httpx, "post", fake_post)
    return calls


def test_ticket_card_html_shows_status_facts_and_who_said_what() -> None:
    page = streamlit_app.ticket_card_html(
        Ticket.model_validate(
            _ticket(
                "SD-14",
                "In Progress",
                ["We are sending a new cable.", "Reply from a@novatech.example: Thanks!"],
            )
        )
    )
    assert "sd-st-progress" in page and "In Progress" in page
    assert "<i>Category</i> IT" in page and "<i>Priority</i> High" in page
    assert "<b>Support team</b> We are sending a new cable." in page
    assert "<b>You</b> Thanks!" in page
    empty = streamlit_app.ticket_card_html(Ticket.model_validate(_ticket("SD-1")))
    assert "No updates yet." in empty


def test_a_ticket_card_posts_a_comment_and_shows_the_updated_ticket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    final = {
        "session_id": "sess-1",
        "reply": "Here's your ticket:\n...",
        "ticket_view": _ticket("SD-14"),
    }
    _patch_stream(monkeypatch, lambda _p: _ndjson(final))
    posted = _patch_post(
        monkeypatch,
        lambda url, body: {
            "session_id": "sess-1",
            "reply": "Sent — I've added your comment to SD-14.",
            "ticket_view": _ticket("SD-14", comments=[f"Reply from me@x.example: {body['text']}"]),
        },
    )
    at = AppTest.from_file(_APP, default_timeout=15).run()
    at.chat_input[0].set_value("what's the status of my ticket?").run()

    assert not at.exception
    assert any("SD-14" in h.value and "sd-st-open" in h.value for h in at.get("html"))
    round_ = at.session_state.ui_round
    at.text_area(key=f"card_{round_}_comment").input("Still flickering.")
    [post] = [b for b in at.button if b.label == "Post comment"]
    post.click().run()

    assert not at.exception
    assert posted == [
        (
            "http://localhost:8000/chat/ticket/comment",
            {
                "session_id": "sess-1",
                "ticket_id": "SD-14",
                "text": "Still flickering.",
                "simulate_outage": None,
            },
        )
    ]
    assert "Sent — I've added your comment to SD-14." in " ".join(b.value for b in at.markdown)
    msgs = at.session_state.messages
    # One card, still where it was and updated in place; the comment and reply come after it.
    [anchor] = [i for i, m in enumerate(msgs) if m.get("widget")]
    assert msgs[anchor]["widget"]["ticket"].comments[-1].endswith("Still flickering.")
    assert [m["text"] for m in msgs[anchor + 1 :]] == [
        "Comment on SD-14: Still flickering.",
        "Sent — I've added your comment to SD-14.",
    ]


def test_a_ticket_list_opens_the_ticket_clicked(monkeypatch: pytest.MonkeyPatch) -> None:
    final = {
        "session_id": "sess-1",
        "reply": "You have 2 tickets...",
        "ticket_choices": [_ticket("SD-2"), _ticket("SD-1", "Resolved")],
    }
    _patch_stream(monkeypatch, lambda _p: _ndjson(final))
    posted = _patch_post(
        monkeypatch,
        lambda url, body: {
            "session_id": "sess-1",
            "reply": "Here's SD-1.",
            "ticket_view": _ticket("SD-1"),
        },
    )
    at = AppTest.from_file(_APP, default_timeout=15).run()
    at.chat_input[0].set_value("status").run()

    rendered = " ".join(b.value for b in at.markdown)
    assert "You have 2 tickets. Open one below" in rendered
    round_ = at.session_state.ui_round
    at.button(key=f"list_{round_}_SD-1").click().run()

    assert not at.exception
    assert posted == [
        (
            "http://localhost:8000/chat/ticket/view",
            {"session_id": "sess-1", "ticket_id": "SD-1", "simulate_outage": None},
        )
    ]
    msgs = at.session_state.messages
    kinds = [(m["widget"]["kind"] if m.get("widget") else None) for m in msgs]
    assert kinds[-3:] == ["list", None, "card"]  # the list stays; "Open SD-1"; the card below
    assert msgs[-2]["text"] == "Open SD-1" and msgs[-1]["widget"]["ticket"].id == "SD-1"
    assert not [b for b in at.button if b.key == f"list_{round_}_SD-1"]  # older list: read-only


def test_only_the_newest_widget_is_live_and_older_ones_become_snapshots() -> None:
    card = {"kind": "card", "key": 2, "ticket": Ticket.model_validate(_ticket("SD-1"))}
    listed = {"kind": "list", "key": 1, "tickets": [Ticket.model_validate(_ticket("SD-1"))]}
    done = {
        "kind": "done",
        "summary": "S",
        "category": "IT",
        "priority": None,
        "outcome": "Created SD-9",
    }
    msgs = [
        {"text": "a", "widget": listed},
        {"text": "b", "widget": card},
        {"text": "c", "widget": done},
        {"text": "d"},
    ]
    assert streamlit_app.active_widget_index(msgs) == 1  # a submitted form is never live
    assert streamlit_app.active_widget_index([{"text": "x"}]) is None
    assert "Created SD-9" in streamlit_app.widget_snapshot_html(done)
    assert "SD-1" in streamlit_app.widget_snapshot_html(listed)
    assert "Updates" in streamlit_app.widget_snapshot_html(card)


def test_a_comment_then_its_read_back_are_labelled_as_two_different_steps() -> None:
    steps = streamlit_app.trace_steps(
        [
            _event("router", "route", "comment  via=form"),
            _event("ticketing", "comment", "SD-15  on_behalf=a@x.example"),
            _event("ticketing", "list", "tickets=2  on_behalf=a@x.example"),
        ],
        [],
    )
    assert [(s.name, s.detail) for s in steps[1:3]] == [
        ("Ticketing · comment", "Reply added to SD-15, as a@x.example"),
        ("Ticketing · re-read", "Read SD-15 back so the card shows your comment, as a@x.example"),
    ]


def test_outage_choice_sends_nothing_when_the_switch_is_off() -> None:
    assert streamlit_app.outage_choice(None) is None
    assert streamlit_app.outage_choice("off") is None
    assert streamlit_app.outage_choice("ticketing") == "ticketing"
    assert set(streamlit_app.OUTAGES) == {
        "off",
        "assistant",
        "answer",
        "drafter",
        "ticketing",
        "assistant_slow",
    }


def test_a_simulated_outage_is_sent_with_the_turn_and_shown_as_a_badge(monkeypatch) -> None:
    final = {
        "session_id": "sess-1",
        "reply": "I'm having trouble reaching the ticketing system right now.",
        "trace": [],
    }
    calls = _patch_stream(monkeypatch, lambda _p: _ndjson(final, []))
    at = AppTest.from_file(_APP, default_timeout=15)
    at.session_state["outage"] = "ticketing"
    at.run()
    assert any("Simulated outage: Jira" in h.proto.body for h in at.get("html"))
    at.chat_input[0].set_value("my tickets").run()

    assert not at.exception
    assert calls[0][1]["simulate_outage"] == "ticketing"


def test_a_turn_timeout_is_sent_with_the_turn_and_shown_as_a_badge(monkeypatch) -> None:
    final = {"session_id": "sess-1", "reply": "Hi!", "trace": []}
    calls = _patch_stream(monkeypatch, lambda _p: _ndjson(final, []))
    at = AppTest.from_file(_APP, default_timeout=15)
    at.session_state["openai_timeout"] = 3
    at.run()
    assert any("Assistant timeout: 3 s" in h.proto.body for h in at.get("html"))
    at.chat_input[0].set_value("hello").run()

    assert not at.exception
    assert calls[0][1]["openai_timeout"] == 3.0


def test_no_turn_timeout_is_sent_while_the_drill_is_at_zero(monkeypatch) -> None:
    final = {"session_id": "sess-1", "reply": "Hi!", "trace": []}
    calls = _patch_stream(monkeypatch, lambda _p: _ndjson(final, []))
    at = AppTest.from_file(_APP, default_timeout=15).run()
    at.chat_input[0].set_value("hello").run()

    assert "openai_timeout" not in calls[0][1]
    assert not any("Assistant timeout" in h.proto.body for h in at.get("html"))


def test_a_retry_step_says_which_attempt_failed_and_what_happens_next() -> None:
    trace = [
        _event(
            "assistant_model",
            "retry",
            "part=answer  attempt=1/3  error=timeout  took=15.0s  elapsed=15.0s  wait=0.5s",
        ),
        _event(
            "assistant_model",
            "retry",
            "part=classifier  attempt=3/3  error=http_503  took=0.2s  elapsed=1.9s  wait=-",
        ),
    ]
    steps = streamlit_app.trace_steps(trace, [], final=False)
    assert [(s.name, s.detail, s.ok) for s in steps] == [
        ("Answer model retry", "Attempt 1/3 timed out after 15.0s · retrying in 0.5s", True),
        (
            "Intent classifier retry",
            "Attempt 3/3 failed (HTTP 503) after 0.2s · giving up after 1.9s in all",
            False,
        ),
    ]


def test_a_retry_does_not_turn_a_successful_reply_into_an_error() -> None:
    trace = [
        _event("assistant_model", "retry", "part=classifier  attempt=1/3  error=timeout"),
        _event("knowledge_base", "search", "hits=2  top=0.71  mode=hybrid"),
    ]
    status = streamlit_app.turn_status(trace, [Citation(doc_id="it-vpn", title="VPN Setup")])
    assert status is not None and status.kind == "answered"


def test_clear_answer_cache_reports_how_many_were_cleared(monkeypatch) -> None:
    calls = _patch_post(monkeypatch, lambda url, body: {"cleared": 3})
    at = AppTest.from_file(_APP, default_timeout=15).run()
    at.button(key="clear_cache").click().run()

    assert not at.exception
    assert calls == [("http://localhost:8000/cache/clear", None)]
    assert [(s.name, s.detail) for s in at.session_state.steps] == [
        ("Resilience drills", "Clear answer cache pressed"),
        ("Answer cache", "Cleared 3 saved answers: every question is searched and answered afresh"),
    ]


def test_turn_status_tells_answered_no_match_cache_and_unavailable_apart() -> None:
    kb = _event("knowledge_base", "search", "hits=5 top=0.70 mode=hybrid")
    cite = [Citation(doc_id="hr-reimbursement-policy", title="Expenses")]

    answered = streamlit_app.turn_status([kb], cite)
    nomatch = streamlit_app.turn_status([kb], [])
    cached = streamlit_app.turn_status([_event("cache", "hit", "mode=dense stored=08:01")], cite)
    down = streamlit_app.turn_status(
        [kb, _event("assistant_model", "generate", "unavailable", ok=False)], []
    )

    assert (answered.kind, answered.mode, answered.text) == ("answered", "Hybrid", "✓ Answered")
    assert (nomatch.kind, nomatch.text) == ("nomatch", "✗ No match")
    assert (cached.kind, cached.mode, cached.cached) == ("answered", "Dense", True)
    assert (down.kind, down.mode, down.problem) == ("error", "Hybrid", "Answer model unavailable")


def test_turn_status_names_a_failed_jira_call_and_skips_turns_that_neither_search_nor_fail() -> (
    None
):
    jira = streamlit_app.turn_status([_event("ticketing", "list", "unavailable", ok=False)], [])

    assert (jira.kind, jira.mode, jira.problem) == ("error", None, "Jira unavailable")
    assert streamlit_app.turn_status([_event("router", "route", "smalltalk")], []) is None


def test_header_pill_shows_flow_mode_and_outcome_and_turns_red_on_an_error() -> None:
    at = datetime(2026, 12, 19, 8, 5)
    ok = streamlit_app.TurnStatus("answered", "Hybrid")
    down = streamlit_app.TurnStatus("error", "Hybrid", "Answer model unavailable")

    good = streamlit_app.header_html(at, "answer", at, None, ok)
    bad = streamlit_app.header_html(at, "answer", at, None, down)

    assert (
        'class="sd-pill sd-pill-answered">8:05 AM · Knowledge answer · Hybrid · ✓ Answered' in good
    )
    assert (
        'class="sd-pill sd-pill-error">8:05 AM · Knowledge answer · Hybrid · ⚠ Unavailable' in bad
    )
    assert 'class="sd-pill">Ready<' in streamlit_app.header_html(at, None, None, None)


def test_an_error_reply_gets_a_label_and_the_header_pill_says_unavailable(monkeypatch) -> None:
    failed = {
        **_ROUTE_EVENT,
        "component": "assistant_model",
        "action": "generate",
        "detail": "unavailable",
        "ok": False,
    }
    searched = {
        **_ROUTE_EVENT,
        "component": "knowledge_base",
        "action": "search",
        "detail": "hits=5 top=0.47 mode=hybrid",
    }
    final = {
        "session_id": "sess-1",
        "route": "answer",
        "reply": "I'm having trouble reaching the assistant service right now.",
        "trace": [searched, failed],
    }
    _patch_stream(monkeypatch, lambda _p: _ndjson(final, []))
    at = AppTest.from_file(_APP, default_timeout=15)
    at.run()
    at.chat_input[0].set_value("How do I request a new laptop?").run()

    bodies = [h.proto.body for h in at.get("html")]
    assert not at.exception
    assert any('class="sd-err-label">⚠ Answer model unavailable' in b for b in bodies)
    assert any("Knowledge answer · Hybrid · ⚠ Unavailable" in b for b in bodies)
    assert any(
        '<span class="sd-chip sd-chip-mode">Hybrid</span>'
        '<span class="sd-chip sd-chip-miss">⚠ Unavailable</span>' in b
        for b in bodies
    )


def test_problem_label_for_a_turn_the_console_could_not_finish() -> None:
    request = httpx.Request("POST", "http://x")
    assert streamlit_app.problem_label(httpx.ConnectError("down")) == "SmartDesk unreachable"
    assert streamlit_app.problem_label(httpx.ReadTimeout("slow")) == "SmartDesk unreachable"
    assert (
        streamlit_app.problem_label(
            httpx.HTTPStatusError("x", request=request, response=httpx.Response(500))
        )
        == "Couldn't finish"
    )


def test_reply_chips_show_the_search_mode_and_the_outcome() -> None:
    answered = streamlit_app.reply_chips_html(streamlit_app.TurnStatus("answered", "BM25"))
    nomatch = streamlit_app.reply_chips_html(streamlit_app.TurnStatus("nomatch", "BM25"))
    cached = streamlit_app.reply_chips_html(
        streamlit_app.TurnStatus("nomatch", "Hybrid", cached=True)
    )
    unreachable = streamlit_app.reply_chips_html(
        streamlit_app.TurnStatus("error", problem="SmartDesk unreachable")
    )

    assert 'sd-chip-mode">BM25<' in answered and 'sd-chip-hit">✓ Answered<' in answered
    assert 'sd-chip-miss">✗ No match<' in nomatch
    assert 'sd-chip-miss">✗ No match<' in cached and 'sd-chip-cache">⚡ From cache<' in cached
    assert "sd-chip-mode" not in unreachable  # no search ran
    assert 'sd-chip-miss">⚠ Unavailable<' in unreachable


def test_each_reply_keeps_its_own_chips_after_later_turns(monkeypatch) -> None:
    def respond(payload: dict[str, object]) -> list[str]:
        searched = {
            **_ROUTE_EVENT,
            "component": "knowledge_base",
            "action": "search",
            "detail": f"hits=5 top=0.5 mode={payload['search_mode']}",
        }
        final = {
            "session_id": "sess-1",
            "route": "answer",
            "reply": "Answer.",
            "citations": [{"doc_id": "it-mfa-setup", "title": "MFA"}]
            if payload["search_mode"] == "dense"
            else [],
            "trace": [searched],
        }
        return _ndjson(final, [])

    _patch_stream(monkeypatch, respond)
    at = AppTest.from_file(_APP, default_timeout=15)
    at.session_state["search_mode"] = "bm25"
    at.run()
    at.chat_input[0].set_value("what if I disagree with my score?").run()
    at.session_state["search_mode"] = "dense"
    at.run()
    at.chat_input[0].set_value("what if I disagree with my score?").run()

    chips = [
        h.proto.body
        for h in at.get("html")
        if h.proto.body.startswith('<div class="sd-chips sd-reply-chips">')
    ]
    assert not at.exception
    assert len(chips) == 2
    assert "BM25" in chips[0] and "✗ No match" in chips[0]
    assert "Dense" in chips[1] and "✓ Answered" in chips[1]


def test_a_cached_refusal_still_says_no_match() -> None:
    hit = _event("cache", "hit", "stored=00:55:30 mode=bm25 answered=no")

    status = streamlit_app.turn_status([hit], [])

    assert (status.kind, status.mode, status.cached) == ("nomatch", "BM25", True)
    pill = streamlit_app.header_html(datetime(2026, 12, 19, 8, 5), "answer", None, None, status)
    assert "Knowledge answer · BM25 · ✗ No match · ⚡ From cache" in pill
