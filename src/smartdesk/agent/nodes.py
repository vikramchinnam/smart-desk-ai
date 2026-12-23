"""Conversation state and the nodes of the LangGraph agent (spec §7.4).

Each node is a thin wrapper over a capability that already exists behind its own seam —
:func:`~smartdesk.agent.answer.answer_question`,
:func:`~smartdesk.agent.escalate.confirm_and_create`,
:func:`~smartdesk.agent.status.lookup_tickets` — so this module adds orchestration, not new
business logic. Every dependency is injected via :class:`AgentDeps`, so the whole graph
runs offline in tests with scripted fakes and no API key.

The design keeps SmartDesk's guarantees intact across a multi-turn chat:

- **Session identity (spec §7.4).** An email is captured once — from any message that
  contains one — into ``state["email"]`` and reused by the escalate/status flows, so the
  employee is never asked twice.
- **Human-in-the-loop (spec §7.2).** Escalation never creates a ticket in one shot: it
  proposes a draft and sets a ``Confirmation`` pending state; the ticket is created only on
  the explicit "yes" *in a following turn*, routed to :meth:`AgentNodes.confirm`.
- **Authorization in code (spec §9).** Status still goes through the single, reporter-
  filtered ``list_tickets_for`` call; the graph exposes no enumeration surface, so no
  routing or injected instruction can widen a lookup beyond the session email.
- **No hallucination (spec §10).** Greetings and out-of-scope messages are answered by
  fixed canned replies, never by the model.

The ``pending`` field is what carries context across turns: the router inspects it before
classifying, so a bare "yes" or a ticket number is interpreted against what SmartDesk last
asked rather than being (mis)classified as a fresh intent.
"""

import re
from dataclasses import dataclass
from typing import Literal, TypedDict

from pydantic import BaseModel

from smartdesk.agent.answer import (
    Answerer,
    AskResult,
    Retriever,
    answer_from_grounded,
    answer_question,
    retrieve_grounded,
)
from smartdesk.agent.cache import AnswerStore
from smartdesk.agent.drafter import TicketDrafter, TicketFields, fallback_fields
from smartdesk.agent.escalate import confirm_and_create, render_draft
from smartdesk.agent.intents import Intent, IntentClassifier
from smartdesk.agent.prompts import OUT_OF_SCOPE_REPLY, SMALLTALK_REPLY
from smartdesk.agent.status import lookup_tickets, render_status, render_ticket_detail
from smartdesk.models import Citation, Ticket, TicketDraft
from smartdesk.resilience import ServiceError
from smartdesk.ticketing.email_map import EmailTicketMap
from smartdesk.ticketing.port import TicketingPort


class Confirmation(BaseModel):
    """Pending human-in-the-loop decision: a drafted ticket awaiting an explicit yes/no.

    The reasons say why the drafter inferred the category and priority, so a client can
    show them beside the fields the employee may change (empty when nothing was inferred).
    """

    draft: TicketDraft
    category_reason: str = ""
    priority_reason: str = ""


class Selection(BaseModel):
    """Pending multi-ticket choice: the employee is picking which ticket to open."""

    tickets: list[Ticket]


class AwaitingEmail(BaseModel):
    """Pending identity capture: a flow is waiting for the employee to give their email."""

    flow: Literal["status", "escalate"]


class TicketOffer(BaseModel):
    """Pending offer: SmartDesk refused ``question`` and offered to raise a ticket for it."""

    question: str


class ReplyConfirmation(BaseModel):
    """Pending HITL decision: the employee's reply to the support team, awaiting yes/no."""

    ticket_id: str
    text: str


Pending = Confirmation | Selection | AwaitingEmail | TicketOffer | ReplyConfirmation


class ConversationState(TypedDict, total=False):
    """The state threaded through the graph for one turn (persisted by the facade).

    ``history`` is supplied read-only by the caller (:class:`~smartdesk.agent.conversation.
    Conversation`); the graph never mutates it. ``next_node`` is internal routing scratch.
    """

    user_message: str
    email: str | None
    pending: Pending | None
    history: list[tuple[str, str]]
    last_question: str | None
    draft_issue: str | None
    ticket_in_view: str | None
    next_node: str
    reply: str
    citations: list[Citation]
    ticket_shown: Ticket | None  # this turn opened one ticket (for a client's ticket card)
    ticket_choices: list[Ticket]  # this turn listed several to choose from


@dataclass
class AgentDeps:
    """Everything the nodes need, injected so the graph is testable offline."""

    retriever: Retriever
    answerer: Answerer
    port: TicketingPort
    email_map: EmailTicketMap
    classifier: IntentClassifier
    answer_cache: AnswerStore | None = None
    """Reuses knowledge-base answers to repeated questions; None turns caching off."""
    drafter: TicketDrafter | None = None
    """Writes the ticket's summary, description, category and priority; None: plain draft."""


# The domain is dot-separated labels, so a sentence's full stop is never part of the email.
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# "reply to SD-6: it's a Dell" (also "reply SD-6 - ..."): an explicit reply to one ticket.
_REPLY_TO_RE = re.compile(
    r"^\s*reply(?:\s+to)?\s+([A-Za-z][A-Za-z0-9]*-\d+)\s*[:,-]?\s*(.*)$",
    re.IGNORECASE | re.DOTALL,
)
_YES = {"yes", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm", "create", "go", "please"}
_NO = {"no", "nope", "nah", "cancel", "stop", "don't", "dont", "nevermind"}


def _extract_email(text: str) -> str | None:
    """The first email-looking token in ``text``, or None."""
    match = _EMAIL_RE.search(text)
    return match.group(0) if match else None


# Words that may accompany a yes without changing it ("yes, go ahead and create it please"),
# including giving an email with it ("yes, my email is dana@x.com").
_AGREEMENT = {
    "ahead", "do", "it", "that", "this", "one", "raise", "open", "file", "log", "submit",
    "send", "a", "the", "ticket", "reply", "for", "me", "then", "thanks", "thank", "you",
    "right", "correct", "sounds", "good", "great", "fine", "perfect", "absolutely",
    "definitely", "and", "now", "just", "so", "alright", "cool", "works", "of", "course",
    "i", "i'd", "id", "would", "like", "love", "that's", "thats", "let's", "lets", "it's",
    "its", "i'm", "im", "my", "email", "is", "here",
}  # fmt: skip
# Phrases that read as agreement even though they contain a no-word.
_AGREEING_PHRASES = re.compile(r"\bno (?:problem|worries)\b|\bn/a\b")
# Words with inner apostrophes ("that's"), so quotes around a word ("'yes'") don't stick.
_WORD_RE = re.compile(r"[a-z]+(?:'[a-z]+)*")


def _words(text: str) -> list[str]:
    """The lower-cased words of ``text``, ignoring punctuation and any email address.

    "No problem" / "no worries" / "N/A" become "fine", so they never read as a refusal.
    """
    text = _AGREEING_PHRASES.sub(" fine ", _EMAIL_RE.sub(" ", text.lower()))
    return _WORD_RE.findall(text)


def _is_yes(text: str) -> bool:
    """An explicit agreement: a yes-word, and nothing but agreement words around it.

    "Yes, go ahead" and "please do" agree; "please raise a ticket, my laptop won't boot" or
    "please change the summary" do not — they say something new, so they must never confirm
    a pending action (HITL) or stand in for an earlier question. A lone "y" also agrees.
    """
    words = _words(text)
    if words == ["y"]:
        return True
    return any(w in _YES for w in words) and all(w in _YES or w in _AGREEMENT for w in words)


def _is_no(text: str) -> bool:
    """A refusal: the message opens with a no-word ("no", "no, thanks", "cancel that"),
    or is a lone "n"."""
    words = _words(text)
    return words == ["n"] or (bool(words) and words[0] in _NO)


def _is_email_reply(text: str) -> bool:
    """A short reply that is essentially just an email ("dana@x.com", "it's dana@x.com")."""
    email = _extract_email(text)
    return email is not None and len(text.replace(email, " ").split()) <= 3


TICKET_DECLINED = (
    "No problem — I won't create that ticket. Let me know if there's anything else I can help with."
)


def created_reply(ticket: Ticket) -> str:
    """What SmartDesk says once a ticket exists: its id and a link to track it."""
    link = f" ({ticket.url})" if ticket.url else ""
    return f"Done — I've created ticket {ticket.id}{link}. You can ask me for its status any time."


def _choose_issue(issue: str, last_question: str | None, message: str) -> str:
    """What to describe in the ticket.

    When the employee simply agrees to escalate ("yes, raise a ticket") right after a
    question SmartDesk could not answer, the useful description is that original question,
    not the bare agreement.
    """
    if last_question and _is_yes(message):
        return last_question
    return issue


def _parse_choice(message: str, tickets: list[Ticket]) -> Ticket | None:
    """Resolve a selection reply to one ticket: by list position, then by ticket id."""
    number = re.search(r"\d+", message)
    if number:
        index = int(number.group(0))
        if 1 <= index <= len(tickets):
            return tickets[index - 1]
    upper = message.strip().upper()
    for ticket in tickets:
        if ticket.id.upper() in upper:
            return ticket
    return None


def _not_your_ticket(ticket_id: str) -> str:
    """Refusal for a ticket that is missing or someone else's, without saying which."""
    return f"I couldn't find {ticket_id} among your tickets, so I can't reply to it."


class AgentNodes:
    """The graph's nodes, bound to one set of injected dependencies.

    Each method takes the current state and returns the keys to update (LangGraph merges
    them). A method that wants to *keep* a pending state across the turn simply omits
    ``pending`` from its return value, leaving the channel's value in place.
    """

    def __init__(self, deps: AgentDeps) -> None:
        self._deps = deps

    # -- entry: capture identity, then decide where the turn goes ---------------------------

    def triage(self, state: ConversationState) -> ConversationState:
        """Triage the turn: capture any email in the message and choose the next node.

        A pending state (an unfinished confirmation, selection, or email request) always
        wins over classification, so a follow-up turn is read in the context SmartDesk set.
        """
        message = state["user_message"]
        email = _extract_email(message) or state.get("email")
        out: ConversationState = {"email": email}
        pending = state.get("pending")
        if isinstance(pending, Confirmation):
            out["next_node"] = "confirm"
        elif isinstance(pending, ReplyConfirmation):
            out["next_node"] = "confirm_reply"
        elif isinstance(pending, Selection):
            out["next_node"] = "select"
        elif isinstance(pending, AwaitingEmail) and email:
            # The email asked for (or already known, e.g. kept from a turn that failed).
            out["next_node"] = pending.flow
        elif isinstance(pending, TicketOffer) and (_is_yes(message) or _is_email_reply(message)):
            # Accepting the offer that came with a refusal: escalate the refused question.
            out["next_node"] = "escalate"
            out["draft_issue"] = pending.question
            out["pending"] = None
        elif isinstance(pending, TicketOffer) and _is_no(message):
            out["next_node"] = "decline_offer"
            out["pending"] = None
        else:
            # Any other reply (including ignoring an offer) is a fresh turn.
            out["pending"] = None
            if _REPLY_TO_RE.match(message):
                out["next_node"] = "reply"  # explicit, so no need to ask the classifier
                return out
            intent = self._deps.classifier.classify(message, state.get("history", []))
            out["next_node"] = intent.value
            if intent == Intent.ANSWER:
                out["last_question"] = message
        return out

    @staticmethod
    def route(state: ConversationState) -> str:
        """The conditional-edge selector: the node name chosen by :meth:`triage`."""
        return state["next_node"]

    # -- the three capabilities -------------------------------------------------------------

    def answer(self, state: ConversationState) -> ConversationState:
        """Grounded, cited answer from the knowledge base, or a refusal that offers a ticket."""
        question = state["user_message"]
        result = self._answer(question)
        # A refusal ends by offering a ticket; remember the question so a "yes" can accept it.
        pending = None if result.answered else TicketOffer(question=question)
        return {"reply": result.answer, "citations": result.citations, "pending": pending}

    def _answer(self, question: str) -> AskResult:
        """The stored answer to a repeated question, or a fresh one (stored for next time)."""
        cache = self._deps.answer_cache
        if cache is None:
            return answer_question(question, self._deps.retriever, self._deps.answerer)
        mode = getattr(self._deps.retriever, "mode", None)  # answers differ by search mode
        if cache.needs_search(mode):
            # Compare: the search is the point (its ranking table), so always run it; only
            # the answer model is skipped when the answer is already cached.
            grounded = retrieve_grounded(question, self._deps.retriever)
            hit = cache.get(question, mode)
            if hit is not None:
                return hit.result
            result = answer_from_grounded(question, grounded, self._deps.answerer)
        else:
            hit = cache.get(question, mode)
            if hit is not None:
                return hit.result
            result = answer_question(question, self._deps.retriever, self._deps.answerer)
        cache.put(question, mode, result)
        return result

    def decline_offer(self, state: ConversationState) -> ConversationState:
        """The employee turned down the ticket offered with a refusal."""
        return {
            "reply": "No problem — I won't raise a ticket. Let me know if there's anything "
            "else I can help with.",
            "citations": [],
        }

    def escalate(self, state: ConversationState) -> ConversationState:
        """Draft a ticket and ask for confirmation, requesting the email first if unknown."""
        email = state.get("email")
        issue = state.get("draft_issue") or state["user_message"]
        if not email:
            return {
                "pending": AwaitingEmail(flow="escalate"),
                "draft_issue": issue,
                "reply": (
                    "I can raise a support ticket for that. What's your email address so I "
                    "can attach it to the ticket?"
                ),
            }
        issue_text = _choose_issue(issue, state.get("last_question"), state["user_message"])
        fields = self._draft_fields(issue_text, state.get("history", []))
        draft = TicketDraft(
            email=email,
            summary=fields.summary,
            description=fields.description,
            category=fields.category,
            priority=fields.priority,
        )
        return {
            "pending": Confirmation(
                draft=draft,
                category_reason=fields.category_reason,
                priority_reason=fields.priority_reason,
            ),
            "draft_issue": None,
            "reply": render_draft(draft) + "\n\nShall I go ahead and create this ticket? (yes/no)",
        }

    def _draft_fields(self, issue: str, history: list[tuple[str, str]]) -> TicketFields:
        """The drafter's fields, or the plain draft if there is none or it is unavailable."""
        if self._deps.drafter is None:
            return fallback_fields(issue)
        try:
            return self._deps.drafter.draft(issue, history)
        except ServiceError:
            return fallback_fields(issue)  # drafting is a nicety; escalation must still work

    def confirm(self, state: ConversationState) -> ConversationState:
        """Create the drafted ticket only on an explicit yes (spec §7.2, HITL)."""
        pending = state.get("pending")
        assert isinstance(pending, Confirmation)
        draft = pending.draft
        message = state["user_message"]
        if _is_yes(message):
            ticket = confirm_and_create(
                draft, self._deps.port, self._deps.email_map, lambda _draft: True
            )
            assert ticket is not None  # confirm returns True, so a ticket is always created
            return {"pending": None, "reply": created_reply(ticket), "citations": []}
        if _is_no(message):
            return {"pending": None, "reply": TICKET_DECLINED}
        return {
            "reply": "Just to confirm: shall I create the ticket? Please reply yes or no.",
        }

    def status(self, state: ConversationState) -> ConversationState:
        """List the employee's own tickets (scoped to the session email), asking for it first."""
        email = state.get("email")
        if not email:
            return {
                "pending": AwaitingEmail(flow="status"),
                "reply": "Sure — what's the email address you'd like me to check tickets for?",
            }
        tickets = lookup_tickets(email, self._deps.port)
        pending: Pending | None = Selection(tickets=tickets) if len(tickets) > 1 else None
        # A single ticket is now "in view": a following reply to support goes on it.
        in_view = tickets[0].id if len(tickets) == 1 else None
        return {
            "pending": pending,
            "ticket_in_view": in_view,
            "reply": render_status(email, tickets),
            "citations": [],
            "ticket_shown": tickets[0] if len(tickets) == 1 else None,
            "ticket_choices": tickets if len(tickets) > 1 else [],
        }

    def select(self, state: ConversationState) -> ConversationState:
        """Open the ticket the employee picked from a multi-ticket list."""
        pending = state.get("pending")
        assert isinstance(pending, Selection)
        chosen = _parse_choice(state["user_message"], pending.tickets)
        if chosen is None:
            return {
                "reply": "Please reply with the number of the ticket you'd like to see "
                f"(1–{len(pending.tickets)}).",
            }
        return {
            "pending": None,
            "ticket_in_view": chosen.id,
            "reply": "Here's that ticket:\n" + render_ticket_detail(chosen),
            "ticket_shown": chosen,
        }

    # -- replying to the support team on a ticket -------------------------------------------

    def reply(self, state: ConversationState) -> ConversationState:
        """Draft the employee's reply to one of their tickets and ask for confirmation.

        The ticket is the one named explicitly ("reply to SD-6: ..."), else the one just
        shown. It must be one of the employee's own tickets, checked through the same
        reporter-scoped read as status (spec §9).
        """
        message = state["user_message"]
        explicit = _REPLY_TO_RE.match(message)
        if explicit:
            ticket_id: str | None = explicit.group(1).upper()
            text = explicit.group(2).strip()
        else:
            ticket_id, text = state.get("ticket_in_view"), message.strip()
        email = state.get("email")
        if not email or not ticket_id or not text:
            return {
                "pending": None,
                "reply": "Which ticket would you like to reply to? Ask me for your ticket "
                'status first, or say "reply to SD-6: your message".',
                "citations": [],
            }
        if ticket_id not in {t.id for t in lookup_tickets(email, self._deps.port)}:
            return {"pending": None, "reply": _not_your_ticket(ticket_id), "citations": []}
        return {
            "pending": ReplyConfirmation(ticket_id=ticket_id, text=text),
            "reply": f'I\'ll add this reply to {ticket_id}:\n  "{text}"\n\n'
            "Send it to the support team? (yes/no)",
            "citations": [],
        }

    def confirm_reply(self, state: ConversationState) -> ConversationState:
        """Post the drafted reply only on an explicit yes (HITL, like ticket creation)."""
        pending = state.get("pending")
        assert isinstance(pending, ReplyConfirmation)
        message = state["user_message"]
        email = state.get("email")
        if _is_yes(message) and email:
            if not self._deps.port.add_comment(email, pending.ticket_id, pending.text):
                return {"pending": None, "reply": _not_your_ticket(pending.ticket_id)}
            return {
                "pending": None,
                "reply": f"Sent — I've added your reply to {pending.ticket_id}. The support "
                "team will see it on the ticket.",
            }
        if _is_no(message):
            return {"pending": None, "reply": "No problem — I won't send that reply."}
        return {"reply": "Just to confirm: shall I send that reply? Please reply yes or no."}

    # -- graceful non-business replies (deterministic, never model output) ------------------

    def smalltalk(self, state: ConversationState) -> ConversationState:
        return {"reply": SMALLTALK_REPLY, "citations": []}

    def out_of_scope(self, state: ConversationState) -> ConversationState:
        return {"reply": OUT_OF_SCOPE_REPLY, "citations": []}
