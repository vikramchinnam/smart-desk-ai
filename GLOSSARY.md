# SmartDesk AI

A first-line IT and HR help desk agent for an organisation. It answers employee questions from a curated knowledge base, escalates questions it cannot answer by raising support tickets, and reports the status of tickets an employee has raised.

## Language

**Employee**:
A member of the organisation who asks SmartDesk questions and raises support tickets. The end user of the system.
_Avoid_: User, customer, agent

**Agent**:
SmartDesk AI itself — the automated first-line responder. When "agent" is ambiguous with a human support agent, say "SmartDesk" for the former and "human agent" for the latter.

**Knowledge Base**:
The curated corpus of IT and HR documents SmartDesk answers from. The sole source of truth for a grounded answer.
_Avoid_: Corpus, docs, index

**Grounded Answer**:
An answer produced solely from retrieved Knowledge Base content, attributed to the sources it draws on. An answer with no supporting Knowledge Base content is not a grounded answer and must not be given.
_Avoid_: Response, completion

**Escalation**:
What happens when SmartDesk cannot produce a grounded answer: instead of guessing, it raises a Support Ticket for a human to handle.
_Avoid_: Fallback, handoff

**Support Ticket**:
A help request recorded on the external ticketing platform, created when SmartDesk escalates. Belongs to the Employee who raised it and carries a status that the Employee can later check.
_Avoid_: Issue, case, request
