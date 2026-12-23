# `nodes.py`

## Responsibility

The conversation state and the nodes of the LangGraph agent (spec §7.4). Each node is a
thin wrapper over a capability that already exists behind its own seam — it adds
orchestration, not new business logic.

## Public interface

- `ConversationState` (TypedDict) — the state threaded through the graph for one turn:
  `user_message`, `email`, `pending`, `history`, `last_question`, `draft_issue`, and the
  outputs `reply` / `citations` (plus internal `next_node` routing scratch).
- `Pending` = `Confirmation(draft)` | `Selection(tickets)` | `AwaitingEmail(flow)` |
  `TicketOffer(question)` | `ReplyConfirmation(ticket_id, text)`: the cross-turn context a
  follow-up turn is interpreted against.
- `AgentDeps` — the injected dependencies: `retriever`, `answerer`, `port`, `email_map`,
  `classifier`.
- `AgentNodes(deps)` — the nodes bound to one dependency set: `triage` (+ the `route`
  selector), `answer`, `escalate`, `confirm`, `status`, `select`, `decline_offer`,
  `reply`, `confirm_reply`, `smalltalk`, `out_of_scope`.

## Why it's shaped this way

The capabilities are reused, not reimplemented:
[`answer_question`](answer.md), [`confirm_and_create`/`render_draft`](escalate.md), and
[`lookup_tickets`/`render_status`](status.md). So the guarantees proven for those seams
hold unchanged inside the conversation:

- **Session identity (§7.4).** `triage` captures any email in a message into `state.email`
  once, and the escalate/status flows reuse it — the employee is never asked twice.
- **Human-in-the-loop (§7.2).** `escalate` only *drafts* and sets a `Confirmation` pending
  state; `confirm` creates the ticket solely on an explicit "yes" in a following turn. The
  one-shot CLI path still enforces HITL via an injected confirm callable; here the same
  guarantee is expressed across turns.
- **Authorization in code (§9).** `status` goes through the single reporter-filtered
  `list_tickets_for`; the graph exposes no enumeration surface, so no routing or injected
  instruction widens a lookup beyond the session email.
- **No hallucination (§10).** `smalltalk`/`out_of_scope` return fixed strings, never model
  output.

`pending` is the whole multi-turn mechanism: `triage` inspects it *before* classifying, so
a bare "yes", a ticket number, or an email reply is read in the context SmartDesk last set
rather than being (mis)classified as a fresh intent. A node keeps a pending state across a
turn simply by not writing `pending` in its return value.

`answer` asks `AgentDeps.answer_cache` first (when there is one), keyed by the message and the
retriever's search mode: on a hit it skips the search and the answer model, on a miss it
answers and stores the result (see [`cache.md`](cache.md)).

A refusal from `answer` ends by offering a ticket, so it sets `TicketOffer(question)`. On the
next turn, a yes or a short email reply escalates the refused question (still through the
`Confirmation` step), a no goes to `decline_offer`, and anything else clears the offer and
is classified as a fresh turn.

**Replying to the support team.** When `status` shows exactly one ticket (or `select` opens
one), that ticket is `ticket_in_view`. A following message the classifier labels `reply`
(it sees the ticket and its updates in the history) becomes a draft reply on that ticket.
An explicit "reply to SD-6: …" skips the classifier and works at any time. `reply` checks
the ticket is one of the employee's own through the same reporter-scoped read as status,
then sets `ReplyConfirmation`. `confirm_reply` posts it via `port.add_comment` only on an
explicit yes, the same human-in-the-loop rule as ticket creation.

## How it's verified

[`tests/test_graph.py`](../../../tests/test_graph.md) — routing, email memory, HITL
confirm/decline across turns, multi-ticket selection, the non-disclosing none-found path,
no-retrieval smalltalk/out-of-scope, and the prompt-injection isolation test.
