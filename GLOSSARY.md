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

**Service Account**:
The single Jira login SmartDesk uses to create and read every Support Ticket. Jira's own "reporter" field is therefore always the Service Account. The Employee a ticket belongs to is recorded on the ticket as a **Reporter Label** (`reporter:<email>`, lower-cased), and status lookups search on that label. See ADR-0001.
_Avoid_: Bot user, admin account

**Ticket Reply**:
The Employee's answer or follow-up to the support team on one of their own Support Tickets, posted to the ticket as a comment attributed to their email ("Reply from <email>: …"). Like a Support Ticket, it is shown for confirmation first and only posted on an explicit yes.
_Avoid_: Comment (from the Employee's side), message, note

**Ticket Draft**:
A proposed Support Ticket — the Employee's email, summary, and description (category and priority optional) — assembled and shown for review before anything is created. Its mandatory fields are guaranteed present by construction, and a ticket is created from it only after the Employee explicitly confirms (human-in-the-loop); SmartDesk never creates one silently.
_Avoid_: Draft ticket, pending ticket

**Conversation**:
A single multi-turn exchange between an Employee and SmartDesk, orchestrated by the LangGraph agent. It routes each turn to one flow (Grounded Answer, Escalation, or ticket status), remembers the Employee's email for its duration (the **Session**), and carries context across turns (a confirmation or a ticket choice spans turns). The `Conversation` object owns all session state.
_Avoid_: Chat, thread, dialogue

**Session**:
The lifespan of one Conversation, within which the Employee's self-asserted email is established once and reused. Ticket status lookups are bound to the Session's email; changing identity requires explicitly re-entering an email. No memory persists across Sessions (cross-session memory is deferred).
_Avoid_: Login, connection

**Intent**:
Which flow a single Conversation turn belongs to — one of: answer (a Knowledge Base question), escalate (raise a Support Ticket), status (check raised tickets), smalltalk (greetings), or out-of-scope. The LangGraph router classifies each turn into exactly one Intent before dispatching it.
_Avoid_: Command, action, route
