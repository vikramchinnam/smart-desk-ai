# `conversation.py`

## Responsibility

The conversation facade — one object an Employee talks to across many turns (spec §7.4) —
and the single owner of the session's memory.

## Public interface (the seam)

- `Conversation(deps: AgentDeps, recorder: TraceRecorder | None = None)` — a stateful
  multi-turn session. Its dependencies are wrapped with [`traced_deps`](trace.md), so every
  turn is traced.
  - `send(message, on_event=None) -> Reply` — advance the conversation one turn and return
    SmartDesk's reply. `on_event`, if given, receives each trace event as it is recorded,
    so a client can show the steps live (used by `/chat/stream`). `search_mode` (keyword
    only: `dense`, `bm25`, `hybrid` or `compare`) switches the
    [`SwitchableRetriever`](../retrieval/switch.md) for this and later turns; it raises
    `ValueError` if the retriever has a fixed mode.
  - `submit_ticket(edits: TicketEdits | None, on_event=None) -> Reply` — the ticket form's
    route: create the pending draft with the employee's edits to summary, description,
    category and priority (never the email, which stays the session's), or cancel it
    (`None`). Submitting is the explicit confirmation, and the ticket goes through the same
    `confirm_and_create` step as replying "yes". Raises `NoDraftError` when no draft is
    waiting, so a second click can't create a duplicate. A ticketing outage keeps the edited
    draft for a retry.
  - `view_ticket(ticket_id, on_event=None) -> Reply` — open one of the employee's own tickets
    (a list's Open or a card's Refresh), via the same reporter-scoped lookup as status.
  - `comment_on_ticket(ticket_id, text, on_event=None) -> Reply` — post the employee's
    comment (the click is the confirmation) through the ownership-checked `add_comment`,
    then show the ticket again with the comment. A missing ticket and someone else's ticket
    get the same answer (spec §9).
  - `email` — the self-asserted email established this session, if any (spec §9).
- `Reply` — one turn's response: `text` plus `citations` (empty unless it's an answer),
  `ticket_draft` and `draft_reasons` (the ticket awaiting confirmation, for a form),
  `ticket_view` (the one ticket a turn opened, for a card) and `ticket_choices` (tickets
  listed to choose from),
  `route` (the flow the turn took) and `trace` (the route and each backend call, in order —
  also on a degraded turn, where the failed call is marked).

## Why it's shaped this way

The [graph](graph.md) is a pure state-in/state-out function; the facade is the one place
that *remembers* — it holds the email, any `pending` state, the running history, and the
last question, and threads them through the graph on each `send`. Concentrating memory here
(rather than in a LangGraph checkpointer) keeps the session easy to reason about and test,
and leaves domain models in process memory rather than serialised. `citations` are reseeded
empty each turn, so they never leak from an answer turn into a later reply.

This is the seam the CLI (`smartdesk chat`) drives today; a FastAPI/Streamlit surface (T10)
can sit in front of the very same object without change.

`send` is also the **graceful-degradation boundary** (spec §10): if a backend (the assistant
model or the ticketing system) is unreachable even after retries, the nodes raise a
[`ServiceError`](../resilience.md), which `send` catches and turns into a polite reply —
leaving session state (email, pending confirmation/selection) untouched, so simply repeating
the turn retries once the backend recovers.

## How it's verified

[`tests/test_graph.py`](../../../tests/test_graph.md) drives whole conversations through
`send`, and [`tests/test_cli.py`](../../../tests/test_cli.md) covers the `chat` loop against
a fake conversation.

## After a backend outage

A turn that hits a `ServiceError` returns the polite message and leaves the session state as
it was, so repeating the turn retries. The exception is an email given in that turn: it is
kept, so the employee isn't asked for it again. A pending email request only captures a reply
that has an email in it. Anything else is a fresh turn, so the conversation can't get stuck
re-asking.
