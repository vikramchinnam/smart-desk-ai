# `escalate.py`

## Responsibility

Turn a request the agent cannot answer into a support ticket, **human-in-the-loop**
(spec §7.2). Code-side enforcement of "never create a ticket silently".

## Public interface (the seam)

- `render_draft(draft: TicketDraft) -> str` — the draft as shown for review.
- `confirm_and_create(draft, port, email_map, confirm) -> Ticket | None`
- `Confirm = Callable[[str], bool]` — shown the rendered draft, returns the decision.

## Why it's shaped this way

The HITL rule is enforced in testable code, not in a CLI prompt: `confirm_and_create`
calls `port.create_ticket` **only** when `confirm` returns `True`. Declined → returns
`None`, the port is never called, nothing is persisted. On approval it records the durable
`email → ticket` link (via `EmailTicketMap`) *before* returning. Mandatory-field collection
is guaranteed upstream by `TicketDraft` construction, so a draft that reaches here is
already valid.

Confirmation is injected as a callable so tests drive both branches deterministically; the
CLI wires a real y/n prompt (`--yes` to confirm non-interactively; an unreadable stdin
defaults to "no").

## How it's verified

[`tests/test_ticketing.py`](../../../tests/test_ticketing.py) — creates only after
confirmation, declining creates nothing, the confirmer is shown the draft, and optional
fields render only when set.
