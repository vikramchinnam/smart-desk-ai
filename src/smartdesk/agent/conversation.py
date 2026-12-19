"""The conversation facade: one object an employee talks to across many turns (spec §7.4).

:class:`Conversation` owns the session's memory. It holds the email, any pending state
(an unfinished confirmation / selection / email request), the running history, and the
last question asked, and threads them through :func:`~smartdesk.agent.graph.build_graph`'s
graph on every :meth:`send`. The graph itself stays a pure state-in/state-out function; the
facade is the single place that remembers, so the memory is easy to reason about and test.

This is the seam the CLI (``smartdesk chat``) and the tests drive; the FastAPI backend
(:mod:`smartdesk.api.main`) and its Streamlit client put a browser surface in front of the
very same object (spec §3).
"""

from pydantic import BaseModel

from smartdesk.agent.graph import build_graph
from smartdesk.agent.nodes import AgentDeps, ConversationState, Pending
from smartdesk.agent.trace import TraceEvent, TraceRecorder, traced_deps
from smartdesk.models import Citation
from smartdesk.resilience import ServiceError


class Reply(BaseModel):
    """One turn's response: the text to show plus any citations (empty unless it's an answer).

    ``route`` is the flow the turn took (a graph node name, e.g. ``answer`` or ``confirm``)
    and ``trace`` the route and backend calls made, in order (see :mod:`smartdesk.agent.trace`).
    """

    text: str
    citations: list[Citation] = []
    route: str | None = None
    trace: list[TraceEvent] = []


class Conversation:
    """A stateful, multi-turn session with the SmartDesk agent."""

    def __init__(self, deps: AgentDeps, recorder: TraceRecorder | None = None) -> None:
        self._recorder = recorder or TraceRecorder()
        self._graph = build_graph(traced_deps(deps, self._recorder), self._recorder)
        self._email: str | None = None
        self._pending: Pending | None = None
        self._last_question: str | None = None
        self._draft_issue: str | None = None
        self._ticket_in_view: str | None = None
        self._history: list[tuple[str, str]] = []

    @property
    def email(self) -> str | None:
        """The email established this session, if any (self-asserted; spec §9)."""
        return self._email

    def send(self, message: str) -> Reply:
        """Advance the conversation by one turn and return SmartDesk's reply."""
        state: ConversationState = {
            "user_message": message,
            "email": self._email,
            "pending": self._pending,
            "history": self._history,
            "last_question": self._last_question,
            "draft_issue": self._draft_issue,
            "ticket_in_view": self._ticket_in_view,
            "citations": [],
        }
        self._recorder.drain()  # start the turn with an empty trace
        try:
            result: ConversationState = self._graph.invoke(state)  # type: ignore[assignment]
        except ServiceError as exc:
            # A backend (the assistant model or the ticketing system) is unreachable even
            # after retries. Degrade politely: show the employee a plain message and leave
            # session state (email, pending confirmation/selection) untouched, so simply
            # repeating the turn retries once the backend recovers (spec §10).
            self._history.append(("user", message))
            self._history.append(("assistant", exc.user_message))
            trace = self._recorder.drain()
            route = next((e.detail for e in trace if e.component == "router"), None)
            return Reply(text=exc.user_message, route=route, trace=trace)

        self._email = result.get("email")
        self._pending = result.get("pending")
        self._last_question = result.get("last_question")
        self._draft_issue = result.get("draft_issue")
        self._ticket_in_view = result.get("ticket_in_view")
        reply = Reply(
            text=result["reply"],
            citations=result.get("citations", []),
            route=result.get("next_node"),
            trace=self._recorder.drain(),
        )
        self._history.append(("user", message))
        self._history.append(("assistant", reply.text))
        return reply
