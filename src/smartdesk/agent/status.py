"""Ticket status: report the tickets an employee has raised (spec §7.3).

The read path is deliberately a single call — :func:`lookup_tickets` — that forwards a
single asserted email to :meth:`~smartdesk.ticketing.port.TicketingPort.list_tickets_for`,
where the reporter filter is enforced in code (spec §9). The agent is handed exactly this
capability and no enumeration surface, so no prompt — injected or otherwise — can widen the
scope beyond the asserted email.

Rendering is kept separate and pure so both the "list briefly, let the employee choose"
multi-ticket case and the non-disclosing none-found message are testable without a backend.
The interactive selection across turns belongs to the LangGraph conversation (T9); here a
single-email lookup produces either a brief list or a single ticket's detail.
"""

from smartdesk.models import Ticket
from smartdesk.ticketing.port import TicketingPort

# Shown when an email has no tickets. Phrased identically whether the email is unknown or
# simply has none, so the reply never discloses whether an email exists (spec §9).
_NONE_FOUND = (
    "I couldn't find any support tickets associated with the email you provided. "
    "If you raised one under a different email, try that address."
)


def lookup_tickets(email: str, port: TicketingPort) -> list[Ticket]:
    """The employee's own tickets, newest first — the sole read capability (spec §7.3).

    A thin forward to :meth:`TicketingPort.list_tickets_for`: the authorization boundary
    lives in that one filtered-by-reporter call, and this function adds no way around it.
    """
    return port.list_tickets_for(email)


def render_ticket_detail(ticket: Ticket) -> str:
    """One ticket's live status and comments, as shown to the employee."""
    lines = [f"{ticket.id} — {ticket.status.value}: {ticket.summary}"]
    facts = [
        f"Category: {ticket.category.value}" if ticket.category else "",
        f"Priority: {ticket.priority.value}" if ticket.priority else "",
    ]
    if any(facts):
        lines.append("  " + " · ".join(f for f in facts if f))
    if ticket.url:
        lines.append(f"  Link: {ticket.url}")
    if ticket.comments:
        lines.append("  Latest updates:")
        lines.extend(f"    - {comment}" for comment in ticket.comments)
        lines.append("")
        lines.append(REPLY_HINT)
    return "\n".join(lines)


# Shown under a ticket's updates, so the employee knows they can answer support right here.
REPLY_HINT = "To reply to the support team on this ticket, just type your answer here."


def render_status(email: str, tickets: list[Ticket]) -> str:
    """Render the lookup result: a non-disclosing none message, one detail, or a brief list.

    ``email`` is accepted so the wording can address the employee, but it is never used to
    widen the lookup — the tickets are exactly what :func:`lookup_tickets` returned for it.
    """
    if not tickets:
        return _NONE_FOUND
    if len(tickets) == 1:
        return "Here's your ticket:\n" + render_ticket_detail(tickets[0])
    lines = [f"You have {len(tickets)} tickets. Tell me which one to open for full details:"]
    lines.extend(f"  {i}. {t.id} — {t.status.value}: {t.summary}" for i, t in enumerate(tickets, 1))
    return "\n".join(lines)
