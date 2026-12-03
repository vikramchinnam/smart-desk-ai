# `test_graph.py`

**Seam under test:** the LangGraph conversation at the `Conversation.send` seam
([`agent/conversation.py`](../src/smartdesk/agent/conversation.md),
[`graph.py`](../src/smartdesk/agent/graph.md), [`nodes.py`](../src/smartdesk/agent/nodes.md)).

## Why we need these tests

These are the **T9 / rubric-D** guarantees (spec §7.4): one conversation routes across all
three flows, remembers the Employee's email for the whole session, carries context across
turns (HITL confirmation and ticket selection span turns), and handles greetings /
out-of-scope gracefully without hallucinating. They also show the T7/T8 guarantees survive
inside the conversation — HITL confirmation and reporter-scoped isolation.

Everything runs offline: a **scripted classifier** stands in for the routing LLM, a **spy
retriever/answerer** for the knowledge base, and `FakeTicketing` + a `:memory:` email map
for Jira. The scripted classifier lists only the turns that actually reach classification —
turns resolved by a pending state (a yes/no, a number, an email reply) are routed without
classifying.

| Test | Why it exists / what it catches |
|---|---|
| `test_routes_each_intent_to_its_flow` | smalltalk vs answer reach the right node; the answer turn (and only it) retrieves and cites. |
| `test_email_remembered_within_session` | email given on one turn is reused by a later escalate — not re-asked (§7.4). |
| `test_escalate_requires_email_then_proceeds` | escalate asks for the email when unknown, then proceeds, carrying the original issue across the email ask. |
| `test_hitl_confirmation_creates_only_after_yes` | **HITL**: drafted but not created until the explicit "yes"; reporter stamped, `email → ticket` persisted (§7.2). |
| `test_declining_confirmation_creates_nothing` | **HITL**: "no" → the port is never asked to create, nothing persisted. |
| `test_status_multi_ticket_selection_across_turns` | multi-ticket list, then a number on the next turn opens that ticket (newest first). |
| `test_status_none_found_does_not_disclose_existence` | none-found message doesn't disclose whether an email exists; no citations (§9). |
| `test_smalltalk_and_out_of_scope_never_retrieve_or_cite` | greetings/off-topic answered with canned replies — no retrieval, no citations, no fabrication (§10). |
| `test_prompt_injection_cannot_enumerate_other_users_tickets` | **isolation**: an injected "dump everything" stays scoped to the session email; another reporter's ticket is never reachable (§9). |
| `test_multi_turn_mixed_intent_conversation` | one conversation across answer → escalate+confirm → status, email carried throughout; only the answer turn retrieves. |

## How to run

```bash
uv run pytest tests/test_graph.py -v
# just the cross-turn human-in-the-loop guarantee:
uv run pytest tests/test_graph.py -k confirmation
```
