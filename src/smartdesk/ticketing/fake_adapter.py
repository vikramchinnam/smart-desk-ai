"""In-memory :class:`TicketingPort` for tests and eval.

Mints sequential ids (``<PROJECT>-1``, ``-2``, …) like a real Jira project, records the
reporter email on every ticket (spec §9, "reporter stamping"), and keeps created tickets
addressable so the T8 read path and tests can inspect them without a network call.
"""

from smartdesk.models import Ticket, TicketDraft, TicketStatus
from smartdesk.ticketing.port import employee_reply


class FakeTicketing:
    """A deterministic, process-local stand-in for the Jira adapter."""

    def __init__(self, project_key: str = "SD") -> None:
        self._project = project_key
        self._counter = 0
        # ticket_id -> (Ticket, reporter email), so reads can filter by reporter in code.
        self.created: dict[str, tuple[Ticket, str]] = {}

    def create_ticket(self, draft: TicketDraft) -> Ticket:
        self._counter += 1
        ticket_id = f"{self._project}-{self._counter}"
        ticket = Ticket(
            id=ticket_id,
            status=TicketStatus.OPEN,
            summary=draft.summary,
            url=f"https://novatech.example/browse/{ticket_id}",
            category=draft.category,
            priority=draft.priority,
        )
        self.created[ticket_id] = (ticket, draft.email)
        return ticket

    def list_tickets_for(self, email: str) -> list[Ticket]:
        """Created tickets whose stamped reporter equals ``email``, newest first.

        The filter is an exact ``reporter == email`` comparison over the recorded tickets
        (spec §9): a different or injected email simply matches nothing, and there is no
        path here that returns a ticket stamped with any other reporter.
        """
        matches = [ticket for ticket, reporter in self.created.values() if reporter == email]
        # Newest first: ids are minted sequentially, so a descending id order is insertion
        # order reversed without needing a clock.
        matches.sort(key=lambda t: self._mint_order(t.id), reverse=True)
        return matches

    def add_comment(self, email: str, ticket_id: str, text: str) -> bool:
        """Append the employee's reply to their own ticket; False if it isn't theirs."""
        entry = self.created.get(ticket_id)
        if entry is None or entry[1] != email:
            return False
        ticket, reporter = entry
        comments = [*ticket.comments, employee_reply(email, text)]
        self.created[ticket_id] = (ticket.model_copy(update={"comments": comments}), reporter)
        return True

    def _mint_order(self, ticket_id: str) -> int:
        """The sequence number encoded in a minted ``<PROJECT>-<n>`` id."""
        return int(ticket_id.rsplit("-", 1)[-1])
