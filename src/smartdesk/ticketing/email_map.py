"""Local, persistent ``email → ticket`` map (spec §7.2, §9).

Every ticket the agent creates is recorded here against its reporter email, in a small
SQLite table — the durable write-side mirror of the reporter→ticket link (spec §7.2). The
agent's read capability itself is :meth:`TicketingPort.list_tickets_for`; this map mirrors
the same single-email shape — strictly a per-email lookup, no "list everything" query (spec
§9) — so nothing here widens the read surface either.

Rows are keyed by ``(email, ticket_id)`` and writes are idempotent, so re-recording the
same ticket is a no-op rather than a duplicate. Lookups return tickets most-recent first.
"""

from __future__ import annotations

import sqlite3
import threading

from smartdesk.models import Ticket, TicketStatus

_SCHEMA = """
CREATE TABLE IF NOT EXISTS email_tickets (
    email     TEXT NOT NULL,
    ticket_id TEXT NOT NULL,
    summary   TEXT NOT NULL,
    url       TEXT,
    created   INTEGER NOT NULL,
    PRIMARY KEY (email, ticket_id)
)
"""


class EmailTicketMap:
    """A SQLite-backed store of which tickets a reporter email has raised."""

    def __init__(self, path: str = ":memory:") -> None:
        # The API opens a session's map on one thread and runs each turn on another
        # (``/chat/stream`` uses a worker thread per turn), so the connection must not be
        # pinned to its creating thread; the lock keeps each statement sequence atomic.
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute(_SCHEMA)
            self._conn.commit()

    def record(self, email: str, ticket: Ticket) -> None:
        """Persist the link between a reporter email and a ticket it created."""
        # created: a monotonic sequence so lookups can order newest-first without a clock
        # (the scripts' Date.now() is unavailable here, and we only need relative order).
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(created), 0) + 1 FROM email_tickets"
            ).fetchone()
            self._conn.execute(
                "INSERT OR REPLACE INTO email_tickets (email, ticket_id, summary, url, created) "
                "VALUES (?, ?, ?, ?, ?)",
                (email, ticket.id, ticket.summary, ticket.url, row[0]),
            )
            self._conn.commit()

    def tickets_for(self, email: str) -> list[Ticket]:
        """Tickets recorded for exactly this email, most recent first.

        Filtered by exact reporter email in code (spec §9): there is no query that returns
        another user's tickets, and an unknown email simply yields an empty list without
        disclosing whether it exists. (Statuses here are the recorded values, not live —
        the agent's live read is :meth:`TicketingPort.list_tickets_for`.)
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT ticket_id, summary, url FROM email_tickets WHERE email = ? "
                "ORDER BY created DESC",
                (email,),
            ).fetchall()
        return [
            Ticket(id=ticket_id, status=TicketStatus.OPEN, summary=summary, url=url)
            for ticket_id, summary, url in rows
        ]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
