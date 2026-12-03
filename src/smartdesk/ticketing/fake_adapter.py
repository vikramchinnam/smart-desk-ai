"""In-memory :class:`TicketingPort` for tests and eval.

Mints sequential ids (``<PROJECT>-1``, ``-2``, …) like a real Jira project, records the
reporter email on every ticket (spec §9, "reporter stamping"), and keeps created tickets
addressable so the T8 read path and tests can inspect them without a network call.
"""

from smartdesk.models import Ticket, TicketDraft, TicketStatus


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
        )
        self.created[ticket_id] = (ticket, draft.email)
        return ticket
