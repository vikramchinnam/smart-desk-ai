"""Escalation: turn a request the agent cannot answer into a support ticket (spec §7.2).

The policy this module enforces is **mandatory human-in-the-loop**: a draft is built and
shown, and a ticket is created *only* after explicit confirmation — never silently. The
confirmation itself is injected as a callable, so the rule is enforced in testable code
rather than buried in a CLI prompt: :func:`confirm_and_create` calls the port only when
``confirm`` returns ``True``, and on creation records the durable ``email→ticket`` link
(spec §7.2).

Mandatory-field collection is guaranteed upstream by :class:`~smartdesk.models.TicketDraft`
construction (email/summary/description), so by the time a draft reaches here it is valid.
"""

from collections.abc import Callable

from smartdesk.models import Ticket, TicketDraft
from smartdesk.ticketing.email_map import EmailTicketMap
from smartdesk.ticketing.port import TicketingPort

# Shown a rendered draft, decide whether to create it. Injected so HITL is testable.
Confirm = Callable[[str], bool]


def render_draft(draft: TicketDraft) -> str:
    """Format a draft for review before creation — what the employee confirms."""
    lines = [
        "I'll raise this support ticket:",
        f"  Reporter:    {draft.email}",
        f"  Summary:     {draft.summary}",
        f"  Description: {draft.description}",
    ]
    if draft.category is not None:
        lines.append(f"  Category:    {draft.category.value}")
    if draft.priority is not None:
        lines.append(f"  Priority:    {draft.priority.value}")
    return "\n".join(lines)


def confirm_and_create(
    draft: TicketDraft,
    port: TicketingPort,
    email_map: EmailTicketMap,
    confirm: Confirm,
) -> Ticket | None:
    """Show the draft, and create the ticket only if ``confirm`` approves it.

    Returns the created :class:`~smartdesk.models.Ticket` (with id and link) on approval,
    or ``None`` if declined — in which case the port is never called and nothing is
    persisted. On approval the ``email→ticket`` link is recorded before returning.
    """
    if not confirm(render_draft(draft)):
        return None
    ticket = port.create_ticket(draft)
    email_map.record(draft.email, ticket)
    return ticket
