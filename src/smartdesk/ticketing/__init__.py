"""Ticketing: the write/read seam to the external support platform.

External systems sit behind :class:`~smartdesk.ticketing.port.TicketingPort` so tests and
eval run against an in-memory fake while production talks to Jira Cloud REST (spec §1,
"seams over integrations"). The local ``email→ticket`` map persists the link that makes
the read-side, single-email query path (spec §7.3, §9) meaningful.
"""
