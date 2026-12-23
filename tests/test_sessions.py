"""Behavior of the session registry: idle expiry, the cap, live reconfiguration, and the
HTTP surface over it (``/sessions``, ``/sessions/limits``, the 404 reasons).

Time is a fake clock, so expiry is checked instantly and exactly.
"""

import threading

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from smartdesk.agent.conversation import Reply
from smartdesk.api.main import create_app
from smartdesk.api.sessions import SessionEnded, SessionLimits, SessionRegistry
from smartdesk.config import ConfigError, get_session_settings


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _registry(ttl: int = 60, cap: int = 10) -> tuple[SessionRegistry[object], _Clock]:
    clock = _Clock()
    registry: SessionRegistry[object] = SessionRegistry(
        object, SessionLimits(ttl_seconds=ttl, max_sessions=cap), clock=clock
    )
    return registry, clock


def _ended_reason(registry: SessionRegistry[object], session_id: str) -> str | None:
    with pytest.raises(SessionEnded) as caught:
        registry.get(session_id)
    return caught.value.reason


# -- time-to-live -------------------------------------------------------------------------


def test_a_session_used_within_the_ttl_stays_live() -> None:
    registry, clock = _registry(ttl=60)
    session_id, value = registry.new()
    clock.now += 59
    assert registry.get(session_id) is value


def test_an_idle_session_expires_at_the_ttl() -> None:
    registry, clock = _registry(ttl=60)
    session_id, _ = registry.new()
    clock.now += 60
    assert _ended_reason(registry, session_id) == "expired"
    assert registry.stats().expired == 1
    assert len(registry) == 0


def test_using_a_session_resets_its_idle_clock() -> None:
    registry, clock = _registry(ttl=60)
    session_id, value = registry.new()
    for _ in range(5):  # 200 s in all, but never 60 s idle
        clock.now += 40
        assert registry.get(session_id) is value


def test_ttl_zero_never_expires() -> None:
    registry, clock = _registry(ttl=0)
    session_id, value = registry.new()
    clock.now += 10**9
    assert registry.get(session_id) is value


def test_expired_sessions_are_swept_when_another_session_is_used() -> None:
    registry, clock = _registry(ttl=60)
    registry.new()
    registry.new()
    clock.now += 61
    registry.new()
    assert len(registry) == 1
    assert registry.stats().expired == 2


# -- the cap ------------------------------------------------------------------------------


def test_the_cap_evicts_the_least_recently_used_session() -> None:
    registry, clock = _registry(cap=2)
    first, _ = registry.new()
    clock.now += 1
    second, _ = registry.new()
    clock.now += 1
    registry.get(first)  # first is now the most recently used
    third, _ = registry.new()
    assert _ended_reason(registry, second) == "evicted"
    registry.get(first)
    registry.get(third)
    stats = registry.stats()
    assert (stats.active, stats.evicted) == (2, 1)


def test_an_unknown_id_has_no_end_reason() -> None:
    registry, _ = _registry()
    assert _ended_reason(registry, "never-issued") is None


# -- live reconfiguration -----------------------------------------------------------------


def test_lowering_the_cap_ends_the_oldest_sessions_at_once() -> None:
    registry, clock = _registry(cap=10)
    ids = []
    for _ in range(4):
        ids.append(registry.new()[0])
        clock.now += 1
    stats = registry.configure(SessionLimits(ttl_seconds=60, max_sessions=1))
    assert (stats.active, stats.evicted, stats.max_sessions) == (1, 3, 1)
    assert registry.get(ids[-1]) is not None
    assert _ended_reason(registry, ids[0]) == "evicted"


def test_shortening_the_ttl_expires_idle_sessions_at_once() -> None:
    registry, clock = _registry(ttl=3600)
    session_id, _ = registry.new()
    clock.now += 30
    stats = registry.configure(SessionLimits(ttl_seconds=10, max_sessions=10))
    assert (stats.active, stats.expired, stats.ttl_seconds) == (0, 1, 10)
    assert _ended_reason(registry, session_id) == "expired"


def test_limits_reject_nonsense() -> None:
    with pytest.raises(ValidationError):
        SessionLimits(ttl_seconds=-1)
    with pytest.raises(ValidationError):
        SessionLimits(max_sessions=0)


def test_concurrent_new_sessions_never_exceed_the_cap() -> None:
    registry, _ = _registry(cap=5)

    def make() -> None:
        for _ in range(50):
            registry.new()

    threads = [threading.Thread(target=make) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    stats = registry.stats()
    assert stats.active == 5
    assert stats.evicted == 8 * 50 - 5


# -- configuration ------------------------------------------------------------------------


def test_session_settings_load_without_any_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("SESSION_TTL_SECONDS", "120")
    monkeypatch.setenv("SESSION_MAX_COUNT", "3")
    loaded = get_session_settings(env_file=None)
    assert (loaded.session_ttl_seconds, loaded.session_max_count) == (120, 3)


def test_session_settings_default_to_an_hour_and_500(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SESSION_TTL_SECONDS", raising=False)
    monkeypatch.delenv("SESSION_MAX_COUNT", raising=False)
    loaded = get_session_settings(env_file=None)
    assert (loaded.session_ttl_seconds, loaded.session_max_count) == (3600, 500)


def test_an_invalid_session_setting_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_MAX_COUNT", "0")
    with pytest.raises(ConfigError, match="SESSION_MAX_COUNT"):
        get_session_settings(env_file=None)


# -- over HTTP ----------------------------------------------------------------------------


class _Echo:
    email = None

    def send(self, message: str) -> Reply:
        return Reply(text=f"echo: {message}")


def _client(ttl: int = 60, cap: int = 10) -> tuple[TestClient, _Clock]:
    clock = _Clock()
    app = create_app(
        _Echo, session_limits=SessionLimits(ttl_seconds=ttl, max_sessions=cap), clock=clock
    )
    return TestClient(app), clock


def test_sessions_endpoint_reports_limits_and_counts() -> None:
    client, _ = _client(ttl=60, cap=10)
    client.post("/chat", json={"message": "hi"})
    assert client.get("/sessions").json() == {
        "ttl_seconds": 60,
        "max_sessions": 10,
        "active": 1,
        "expired": 0,
        "evicted": 0,
    }


def test_an_expired_session_gets_a_404_that_says_so() -> None:
    client, clock = _client(ttl=60)
    session_id = client.post("/chat", json={"message": "hi"}).json()["session_id"]
    clock.now += 61
    response = client.post("/chat", json={"message": "again", "session_id": session_id})
    assert response.status_code == 404
    assert response.json()["detail"].startswith("Session expired")
    assert response.headers["X-Session-Ended"] == "expired"


def test_an_evicted_session_gets_a_404_that_says_so() -> None:
    client, clock = _client(cap=1)
    first = client.post("/chat", json={"message": "hi"}).json()["session_id"]
    clock.now += 1
    client.post("/chat", json={"message": "hi"})
    response = client.post("/chat/stream", json={"message": "again", "session_id": first})
    assert response.status_code == 404
    assert response.json()["detail"].startswith("Session closed")
    assert response.headers["X-Session-Ended"] == "evicted"


def test_a_never_issued_session_is_unknown() -> None:
    client, _ = _client()
    response = client.post("/chat", json={"message": "hi", "session_id": "nope"})
    assert response.status_code == 404
    assert response.json()["detail"] == "Unknown session_id."
    assert response.headers["X-Session-Ended"] == "unknown"


def test_limits_can_be_changed_while_running() -> None:
    client, clock = _client(ttl=3600, cap=10)
    session_id = client.post("/chat", json={"message": "hi"}).json()["session_id"]
    clock.now += 20
    stats = client.post("/sessions/limits", json={"ttl_seconds": 10, "max_sessions": 2}).json()
    assert stats == {"ttl_seconds": 10, "max_sessions": 2, "active": 0, "expired": 1, "evicted": 0}
    response = client.post("/chat", json={"message": "again", "session_id": session_id})
    assert response.status_code == 404


def test_invalid_limits_are_rejected() -> None:
    client, _ = _client()
    response = client.post("/sessions/limits", json={"ttl_seconds": 10, "max_sessions": 0})
    assert response.status_code == 422
