"""Behavior of the FastAPI backend at the create_app(factory) seam.

Every test injects a scripted fake conversation, so the HTTP contract — session creation,
per-session memory, citation serialisation, unknown-session handling — is exercised with no
API key, no network, and no real agent.
"""

from fastapi.testclient import TestClient

from smartdesk.agent.conversation import Reply
from smartdesk.api.main import create_app
from smartdesk.models import Citation


class _FakeConversation:
    """A stand-in conversation: records what it was sent and echoes it back.

    ``email`` becomes set once a message contains one, mirroring the real facade enough to
    assert the backend surfaces session identity.
    """

    def __init__(self) -> None:
        self.sent: list[str] = []
        self._email: str | None = None

    @property
    def email(self) -> str | None:
        return self._email

    def send(self, message: str) -> Reply:
        self.sent.append(message)
        if "@" in message:
            self._email = message.strip()
        citations = (
            [Citation(doc_id="it-vpn", title="VPN Setup", section="Install")]
            if "vpn" in message.lower()
            else []
        )
        return Reply(text=f"echo: {message}", citations=citations)


def _client_with_one_fake() -> tuple[TestClient, _FakeConversation]:
    """A client whose factory always hands out the same fake (so we can inspect it)."""
    fake = _FakeConversation()
    return TestClient(create_app(lambda: fake)), fake


def test_health_is_ok() -> None:
    client, _ = _client_with_one_fake()
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_chat_without_session_id_starts_a_session_and_echoes() -> None:
    client, fake = _client_with_one_fake()
    response = client.post("/chat", json={"message": "how do I reset my password?"})
    assert response.status_code == 200
    body = response.json()
    assert body["session_id"]  # a fresh id was minted
    assert body["reply"] == "echo: how do I reset my password?"
    assert body["citations"] == []
    assert fake.sent == ["how do I reset my password?"]


def test_chat_threads_state_across_turns_for_one_session() -> None:
    client, fake = _client_with_one_fake()
    first = client.post("/chat", json={"message": "hi"}).json()
    session_id = first["session_id"]

    second = client.post(
        "/chat", json={"message": "dana@novatech.example", "session_id": session_id}
    )
    body = second.json()
    assert body["session_id"] == session_id  # same session carried forward
    assert body["email"] == "dana@novatech.example"  # identity surfaced from the conversation
    assert fake.sent == ["hi", "dana@novatech.example"]  # both turns hit the same conversation


def test_each_new_session_gets_a_distinct_id_and_its_own_conversation() -> None:
    # A factory that mints a fresh fake per call, so two sessions are genuinely independent.
    app = create_app(_FakeConversation)
    client = TestClient(app)
    one = client.post("/chat", json={"message": "a"}).json()
    two = client.post("/chat", json={"message": "b"}).json()
    assert one["session_id"] != two["session_id"]


def test_chat_serialises_citations() -> None:
    client, _ = _client_with_one_fake()
    body = client.post("/chat", json={"message": "how do I set up the VPN?"}).json()
    assert body["citations"] == [
        {"doc_id": "it-vpn", "title": "VPN Setup", "section": "Install"}
    ]


def test_chat_with_unknown_session_id_returns_404() -> None:
    client, _ = _client_with_one_fake()
    response = client.post("/chat", json={"message": "hi", "session_id": "nope"})
    assert response.status_code == 404


def test_chat_rejects_an_empty_message() -> None:
    client, _ = _client_with_one_fake()
    response = client.post("/chat", json={"message": ""})
    assert response.status_code == 422  # pydantic min_length guard
