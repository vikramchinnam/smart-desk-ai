# SmartDesk AI — annotated screenshots

Screenshots of the three required flows (knowledge-base answer, ticket creation, ticket
status) plus out-of-scope handling and hybrid search, taken from the Streamlit console
running against the live backend: OpenAI for classification, embeddings and answers, and
**Jira Cloud** for tickets. Numbered callouts in each image match the notes in its caption
bar. The employee emails are fictional demo addresses.

Each screenshot shows the chat on the left and, on the right, the **Live trace** of that turn
(each step as it finished) and the **Audit log** of every backend call this session.

## Flow A — question answered from the knowledge base

![Grounded answer with citations, live trace and audit log](screenshots/01-rag-answer.png)

"How do I submit a reimbursement?" is classified as a knowledge-base question, searched with
the hybrid retriever (dense + BM25), and answered only from the matching policy section, with
a `[1]` citation and the source listed. *Rubric: retrieval quality, LLM grounding.*

## Flow B — escalation to a Jira ticket

![A deliberate gap is refused and a ticket is offered](screenshots/02-refusal-ticket-offer.png)

"My monitor keeps flickering" is a deliberate knowledge-base gap (`kb/GAPS.md`). The best
match scores 0.27, under the 0.40 cut-off, so SmartDesk says it doesn't know and offers a
ticket instead of guessing. *Rubric: confidence / escalation logic, no hallucination.*

![SmartDesk asks for the employee's email](screenshots/03-asks-for-email.png)

The email is mandatory and not yet known in this session, so SmartDesk asks for it.

![The ticket draft awaiting confirmation](screenshots/04-ticket-confirmation.png)

The draft (reporter email, summary, description) is shown and nothing is created until the
employee says yes. *Rubric: human-in-the-loop confirmation.*

![Ticket created in Jira with its ID and link](screenshots/05-ticket-created.png)

The ticket is created in Jira on behalf of the employee's email, and the reply gives the
ticket ID and a link. *Rubric: external API integration, post-creation feedback.*

![The email is remembered for a second ticket](screenshots/06-email-remembered.png)

A second request in the same session goes straight to a draft: the email is not asked for
again. *Rubric: multi-turn context.*

## Flow C — ticket status

![Several tickets listed for selection](screenshots/07-status-list.png)

"What's the status of my tickets?" reads the employee's tickets live from Jira, scoped to the
session's email. With more than one, SmartDesk lists them and asks which to open.
*Rubric: status retrieval via API, multiple-ticket handling.*

![The chosen ticket's details](screenshots/08-status-detail.png)

Replying "1" opens that ticket: status, summary and link (and any updates from the support
team, when there are some).

![No tickets for this email](screenshots/09-status-no-tickets.png)

For an email with no tickets, SmartDesk says so clearly, in the same words whether the email
is unknown or simply has none, so it never reveals who has tickets. *Rubric: graceful
handling when no tickets are found.*

## Out-of-scope messages

![An off-topic message gets a polite fixed reply](screenshots/10-out-of-scope.png)

An off-topic message is routed as out of scope and answered with a fixed reply that points
back to what SmartDesk can do; the answer model is never called. *Rubric: out-of-scope /
ambiguous query handling.*

## Hybrid search, with a Compare mode

![Search mode selector and the dense vs hybrid comparison](screenshots/11-search-compare.png)

The console can switch the knowledge-base search per turn (Dense, BM25, Hybrid, Compare).
In Compare mode the trace shows dense search alone beside the hybrid: for "What do I need to
do on my first day at NovaTech?", dense ranks the welcome handbook first and the hybrid ranks
the day-one checklist first. *Bonus: hybrid search with demonstrable improvement.*
