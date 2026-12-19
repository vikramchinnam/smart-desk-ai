"""The ticketing seam: what the agent may do to the external support platform.

:class:`TicketingPort` is deliberately narrow. It exposes exactly three operations: create a
ticket (``create_ticket``, spec §7.2), read the employee's tickets (``list_tickets_for``, spec
§7.3), and add the employee's reply to one of their own tickets (``add_comment``). No adapter,
prompt, or injected instruction can reach a capability the agent was never granted.

The read is the whole of the authorization boundary from spec §9: ``list_tickets_for`` takes
a single asserted email and is filtered by exact reporter email **in code**. There is no
``list_all`` / enumeration operation on this port, so no prompt — injected or otherwise — can
make the agent return another employee's tickets. ``add_comment`` is held to the same rule: it
writes only to a ticket that belongs to the asserted email.
"""

from typing import Protocol

from smartdesk.models import Ticket, TicketDraft


class TicketingPort(Protocol):
    """A support-ticket backend the agent can create tickets on and read back from."""

    def create_ticket(self, draft: TicketDraft) -> Ticket:
        """Create a ticket from a validated draft and return it with its id and link.

        The draft's mandatory fields (email, summary, description) are guaranteed present
        by :class:`~smartdesk.models.TicketDraft` construction, so an adapter may assume
        them. The returned :class:`~smartdesk.models.Ticket` carries the platform id and,
        where the backend provides one, a browse URL.
        """
        ...

    def list_tickets_for(self, email: str) -> list[Ticket]:
        """Tickets reported by exactly this email, most recent first (spec §7.3, §9).

        The *only* read capability the agent is granted, and the authorization boundary:
        the result is scoped strictly to ``email`` — filtered by reporter in code, never in
        a prompt — so there is no way to enumerate or reach another employee's tickets. An
        unknown email yields an empty list without disclosing whether it exists. Each
        returned :class:`~smartdesk.models.Ticket` carries its live status and any comments.
        """
        ...

    def add_comment(self, email: str, ticket_id: str, text: str) -> bool:
        """Add the employee's reply to one of *their own* tickets, as a comment.

        The ticket must belong to ``email``; the adapter checks this in code before
        writing. Returns False, writing nothing, when the ticket doesn't exist or belongs
        to someone else, without saying which. The comment text is
        :func:`employee_reply`, so the support team can see who replied.
        """
        ...


def employee_reply(email: str, text: str) -> str:
    """How an employee's reply reads on the ticket: attributed to their email."""
    return f"Reply from {email}: {text.strip()}"
