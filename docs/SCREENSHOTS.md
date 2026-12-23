# SmartDesk AI — annotated screenshots

Screenshots of the three required flows (knowledge-base answer, ticket creation, ticket
status) plus the answer cache, out-of-scope handling, the "Try these" demo prompts and
hybrid search, taken from the Streamlit console
running against the live backend: OpenAI for classification, embeddings and answers, and
**Jira Cloud** for tickets. Numbered callouts in each image match the notes in its caption
bar. The employee emails are fictional demo addresses.

Each screenshot shows the console as it fits the window: the toolbar (demo prompts and search
mode) under the header, the chat on the left and, on the right, the **Live trace** of that
turn (each step as it finished) and the **Audit log** of every backend call this session.

## Flow A — question answered from the knowledge base

![Grounded answer with citations, live trace and audit log](screenshots/01-rag-answer.png)

"How do I submit a reimbursement?" is classified as a knowledge-base question, searched with
the hybrid retriever (dense + BM25), and answered only from the matching policy section, with
a `[1]` citation and the source listed. The last trace step saves the answer for repeat
questions. *Rubric: retrieval quality, LLM grounding.*

## Answer cache

![A repeated question is answered from the cache](screenshots/02-cache-hit.png)

The same question again, typed in lower case without the question mark, is answered from the
answer cache: one "Answer cache" step replaces the search and the answer model, and the audit
log shows a single cache hit with when the answer was stored. The cache is shared by every
session (Compare reuses Hybrid's answers but still searches, so its table stays fresh), never
stores messages containing an email address, and
expires entries after an hour. *Bonus: answer caching.*

## Flow B — escalation to a Jira ticket

![A deliberate gap is refused and a ticket is offered](screenshots/03-refusal-ticket-offer.png)

"My monitor keeps flickering" is a deliberate knowledge-base gap (`kb/GAPS.md`). The best
match scores 0.27, under the 0.40 cut-off, so SmartDesk says it doesn't know and offers a
ticket instead of guessing. *Rubric: confidence / escalation logic, no hallucination.*

![SmartDesk asks for the employee's email](screenshots/04-asks-for-email.png)

The email is mandatory and not yet known in this session, so SmartDesk asks for it.

![The ticket draft as an editable form](screenshots/05-ticket-confirmation.png)

The ticket drafter writes the summary, description, category and priority from the
conversation, with a reason for each suggestion. They appear as an editable form in the chat,
and nothing is created until the employee presses **Create ticket**.
*Rubric: mandatory and recommended ticket fields, human-in-the-loop confirmation.*

![Ticket created in Jira with its ID and link](screenshots/06-ticket-created.png)

The ticket is created in Jira on behalf of the employee's email. The form collapses in place
to what was sent and its outcome, and the reply below gives the ticket ID and a link. *Rubric: external API integration, post-creation feedback.*

![The email is remembered for a second ticket](screenshots/07-email-remembered.png)

A second request in the same session goes straight to the ticket form: the email is not
asked for again. *Rubric: multi-turn context.*

## Flow C — ticket status

![Several tickets listed for selection](screenshots/08-status-list.png)

"What's the status of my tickets?" reads the employee's tickets live from Jira, scoped to the
session's email. With more than one, SmartDesk lists them, each with its status and an
**Open** button (replying with the number works too).
*Rubric: status retrieval via API, multiple-ticket handling.*

![The ticket card with a comment posted](screenshots/09-status-detail.png)

Open shows the ticket card: status, summary, category, priority, a Jira link and the updates
(the employee's own comments marked "You"). **Post comment** adds a comment to the ticket in
Jira, ownership-checked, and the click is the confirmation. The comment and SmartDesk's reply
follow on the next lines while the card updates in place. The trace shows the comment write,
then the ticket read back. *Rubric: status with comments, updating an existing ticket.*

![No tickets for this email](screenshots/10-status-no-tickets.png)

For an email with no tickets, SmartDesk says so clearly, in the same words whether the email
is unknown or simply has none, so it never reveals who has tickets. *Rubric: graceful
handling when no tickets are found.*

## Out-of-scope messages

![An off-topic message gets a polite fixed reply](screenshots/11-out-of-scope.png)

An off-topic message is routed as out of scope and answered with a fixed reply that points
back to what SmartDesk can do; the answer model is never called. *Rubric: out-of-scope /
ambiguous query handling.*

## "Try these" demo prompts

![The demo prompts panel](screenshots/12-try-these.png)

The toolbar's **Try these** panel groups ready-made prompts by what they show (meaning beats
keywords, exact words help, hybrid has a cost, every mode agrees, safely refused, answer
cache, tickets). Clicking one switches to the search mode it needs and sends it, and a note
says what to expect. Every claim in the panel is re-checked live by
`uv run smartdesk eval demo-prompts`.

## Hybrid search, with a Compare mode

![Search mode selector and the dense vs hybrid comparison](screenshots/13-search-compare.png)

The console can switch the knowledge-base search per turn (Dense, BM25, Hybrid, Compare).
In Compare mode the trace adds a side-by-side table: each rank with the document dense search
alone put there, the document the hybrid put there, and how far BM25 moved it (▲ up, ▼ down,
★ new to the list; documents the hybrid dropped are struck through). For "What do I need to
do on my first day at NovaTech?", dense ranks the welcome handbook first and the hybrid lifts
the day-one checklist two places to the top. This turn was sent from the "Try these" panel, which switched
the selector to Compare. *Bonus: hybrid search with demonstrable improvement.*
