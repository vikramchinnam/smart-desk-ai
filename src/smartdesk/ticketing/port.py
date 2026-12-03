"""The ticketing seam: what the agent may do to the external support platform.

:class:`TicketingPort` is deliberately narrow. For the write path (spec §7.2) it exposes
exactly one operation — ``create_ticket`` — so no adapter, prompt, or injected instruction
can reach a capability the agent was never granted. The read path (``list_tickets_for``,
spec §7.3) lands in T8 and is intentionally absent here; when it arrives it stays a
single-email query with no enumeration surface (spec §9).
"""

from typing import Protocol

from smartdesk.models import Ticket, TicketDraft


class TicketingPort(Protocol):
    """A support-ticket backend the agent can create tickets on."""

    def create_ticket(self, draft: TicketDraft) -> Ticket:
        """Create a ticket from a validated draft and return it with its id and link.

        The draft's mandatory fields (email, summary, description) are guaranteed present
        by :class:`~smartdesk.models.TicketDraft` construction, so an adapter may assume
        them. The returned :class:`~smartdesk.models.Ticket` carries the platform id and,
        where the backend provides one, a browse URL.
        """
        ...
