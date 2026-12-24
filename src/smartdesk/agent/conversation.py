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

from collections.abc import Callable

from pydantic import BaseModel, Field

from smartdesk.agent.escalate import confirm_and_create
from smartdesk.agent.graph import build_graph
from smartdesk.agent.nodes import (
    TICKET_DECLINED,
    AgentDeps,
    Confirmation,
    ConversationState,
    Pending,
    _extract_email,
    created_reply,
)
from smartdesk.agent.status import lookup_tickets
from smartdesk.agent.trace import TraceEvent, TraceRecorder, traced_deps
from smartdesk.models import Category, Citation, Priority, Ticket, TicketDraft
from smartdesk.resilience import ServiceError, retry_listener
from smartdesk.ticketing.port import employee_reply

_ASK_EMAIL_FIRST = (
    "I need your email to find your tickets. Ask me for your ticket status and share it."
)


def _not_yours(ticket_id: str) -> str:
    """The same answer whether the ticket doesn't exist or belongs to someone else (§9)."""
    return f"I couldn't find ticket {ticket_id} among your tickets."


class NoDraftError(LookupError):
    """A ticket form was submitted but no ticket draft is waiting for confirmation."""


class TicketEdits(BaseModel):
    """The fields an employee may change on the drafted ticket before creating it.

    The reporter email is not among them: it is the session's identity, fixed when the
    draft was made, so a ticket is always linked to the person who asked for it.
    """

    summary: str = Field(min_length=1, max_length=120)
    description: str = Field(min_length=1)
    category: Category | None = None
    priority: Priority | None = None


class Reply(BaseModel):
    """One turn's response: the text to show plus any citations (empty unless it's an answer).

    ``route`` is the flow the turn took (a graph node name, e.g. ``answer`` or ``confirm``)
    and ``trace`` the route and backend calls made, in order (see :mod:`smartdesk.agent.trace`).
    """

    text: str
    citations: list[Citation] = []
    route: str | None = None
    trace: list[TraceEvent] = []
    ticket_draft: TicketDraft | None = None
    """The ticket awaiting confirmation after this turn, so a client can show it as a form."""
    draft_reasons: dict[str, str] = {}
    """Why the category and priority were inferred (keys ``category``, ``priority``)."""
    ticket_view: Ticket | None = None
    """The one ticket this turn opened, so a client can show it as a ticket card."""
    ticket_choices: list[Ticket] = []
    """The tickets this turn listed for the employee to choose from."""


class Conversation:
    """A stateful, multi-turn session with the SmartDesk agent."""

    def __init__(self, deps: AgentDeps, recorder: TraceRecorder | None = None) -> None:
        self._recorder = recorder or TraceRecorder()
        self._retriever = deps.retriever
        self._deps = traced_deps(deps, self._recorder)
        self._graph = build_graph(self._deps, self._recorder)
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

    def send(
        self,
        message: str,
        on_event: Callable[[TraceEvent], None] | None = None,
        *,
        search_mode: str | None = None,
    ) -> Reply:
        """Advance the conversation by one turn and return SmartDesk's reply.

        ``on_event``, if given, receives each trace event as it is recorded during the turn,
        so a client can show the steps live; the full trace is also on the returned reply.
        ``search_mode`` (dense, bm25, hybrid or compare) sets how this turn and the following
        ones search the knowledge base; ``None`` keeps the current mode.

        Raises:
            ValueError: if ``search_mode`` is unknown, or this conversation's retriever has a
                fixed mode (it is not a :class:`~smartdesk.retrieval.switch.SwitchableRetriever`).
        """
        if search_mode is not None:
            use = getattr(self._retriever, "use", None)
            if use is None:
                raise ValueError("This conversation's retriever has a fixed search mode.")
            use(search_mode)
        self._recorder.listen(on_event)
        try:
            with retry_listener(self._recorder.record_retry):  # failed model attempts, live
                return self._send(message)
        finally:
            self._recorder.listen(None)

    def _send(self, message: str) -> Reply:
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
            # repeating the turn retries once the backend recovers (spec §10). An email
            # given in this turn is kept, though: the employee shouldn't have to repeat it.
            self._email = _extract_email(message) or self._email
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
            ticket_view=result.get("ticket_shown"),
            ticket_choices=result.get("ticket_choices", []),
            **self._draft_fields(),
        )
        self._history.append(("user", message))
        self._history.append(("assistant", reply.text))
        return reply

    def submit_ticket(
        self,
        edits: TicketEdits | None,
        on_event: Callable[[TraceEvent], None] | None = None,
    ) -> Reply:
        """Create the drafted ticket with the employee's edits, or cancel it (``None``).

        This is the form's (and a future button's) route to the same human-in-the-loop
        step as replying "yes": submitting *is* the explicit confirmation, and the ticket
        goes through :func:`~smartdesk.agent.escalate.confirm_and_create` like any other.

        Raises:
            NoDraftError: if no ticket draft is waiting (already created, cancelled, or the
                conversation moved on).
        """
        pending = self._pending
        if not isinstance(pending, Confirmation):
            raise NoDraftError("No ticket draft is waiting for confirmation.")
        self._recorder.listen(on_event)
        try:
            self._recorder.drain()
            self._recorder.record("router", "route", "confirm  via=form")
            if edits is None:
                self._pending = None
                return self._finish("Cancelled the ticket form", TICKET_DECLINED, "confirm")
            draft = TicketDraft(email=pending.draft.email, **edits.model_dump())
            # Keep the edits, so a retry after an outage resubmits what the employee wrote.
            self._pending = pending.model_copy(update={"draft": draft})
            try:
                ticket = confirm_and_create(
                    draft, self._deps.port, self._deps.email_map, lambda _draft: True
                )
            except ServiceError as exc:
                return self._finish(f"Create ticket: {draft.summary}", exc.user_message, "confirm")
            assert ticket is not None  # confirm returns True, so a ticket is always created
            self._pending = None
            return self._finish(f"Create ticket: {draft.summary}", created_reply(ticket), "confirm")
        finally:
            self._recorder.listen(None)

    def view_ticket(
        self, ticket_id: str, on_event: Callable[[TraceEvent], None] | None = None
    ) -> Reply:
        """Open one of the employee's own tickets with its live status (a card's Open or
        Refresh button). Read through the same reporter-scoped lookup as status (spec §9):
        a ticket that isn't theirs gets the same answer as one that doesn't exist."""
        return self._ticket_action("view", ticket_id, None, on_event)

    def comment_on_ticket(
        self, ticket_id: str, text: str, on_event: Callable[[TraceEvent], None] | None = None
    ) -> Reply:
        """Add the employee's comment to one of their own tickets, then show it again.

        Pressing *Post comment* is the explicit confirmation (as replying "yes" to a drafted
        reply is in the chat). The port checks ownership in code before writing.
        """
        if not text.strip():
            raise ValueError("A comment needs some text.")
        return self._ticket_action("comment", ticket_id, text.strip(), on_event)

    def _ticket_action(
        self,
        action: str,
        ticket_id: str,
        text: str | None,
        on_event: Callable[[TraceEvent], None] | None,
    ) -> Reply:
        email = self._email
        ticket_id = ticket_id.strip().upper()
        said = f"Comment on {ticket_id}: {text}" if text else f"Open {ticket_id}"
        self._recorder.listen(on_event)
        try:
            self._recorder.drain()
            self._recorder.record("router", "route", f"{action}  via=form")
            if not email:
                return self._finish(said, _ASK_EMAIL_FIRST, "status")
            try:
                if text is not None and not self._deps.port.add_comment(email, ticket_id, text):
                    return self._finish(said, _not_yours(ticket_id), "status")
                ticket = next(
                    (t for t in lookup_tickets(email, self._deps.port) if t.id == ticket_id), None
                )
            except ServiceError as exc:
                return self._finish(said, exc.user_message, "status")
            if ticket is None:
                return self._finish(said, _not_yours(ticket_id), "status")
            if text is not None:
                posted = employee_reply(email, text)
                if posted not in ticket.comments:  # the search index can lag a moment
                    ticket = ticket.model_copy(update={"comments": [*ticket.comments, posted]})
                reply_text = (
                    f"Sent — I've added your comment to {ticket_id}. "
                    "The support team will see it on the ticket."
                )
            else:
                reply_text = f"Here's {ticket_id}."
            self._ticket_in_view = ticket_id
            if not isinstance(self._pending, Confirmation):
                self._pending = None  # opening a ticket answers a pending "which one?"
            return self._finish(said, reply_text, "status", ticket_view=ticket)
        finally:
            self._recorder.listen(None)

    def _finish(self, said: str, text: str, route: str, ticket_view: Ticket | None = None) -> Reply:
        """Close a form turn: record it in the history and return its reply."""
        reply = Reply(
            text=text,
            route=route,
            trace=self._recorder.drain(),
            ticket_view=ticket_view,
            **self._draft_fields(),
        )
        self._history.append(("user", said))
        self._history.append(("assistant", text))
        return reply

    def _draft_fields(self) -> dict[str, object]:
        """The pending draft (and its reasons) for a reply, if a ticket awaits confirmation."""
        pending = self._pending
        if not isinstance(pending, Confirmation):
            return {}
        reasons = {"category": pending.category_reason, "priority": pending.priority_reason}
        return {
            "ticket_draft": pending.draft,
            "draft_reasons": {k: v for k, v in reasons.items() if v},
        }
