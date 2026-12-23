# `graph.py`

## Responsibility

Assemble the LangGraph `StateGraph` that orchestrates SmartDesk's flows (spec §7.4).

## Public interface (the seam)

- `build_graph(deps: AgentDeps, recorder: TraceRecorder | None = None) -> CompiledStateGraph`
  — compile the conversation graph wired to injected dependencies. The result is pure over
  its input state: a turn's state in, the next state out. With a `recorder`, the route chosen
  each turn is recorded on it (see [trace](trace.md)).

## Why it's shaped this way

The topology is a shallow hub-and-spoke: `START → triage`, a conditional edge from `triage`
dispatching to exactly one capability node (via `AgentNodes.route`), and that node → `END`.
All multi-turn behaviour lives in the `pending` field ([`nodes.py`](nodes.md)), not in graph
shape, so the graph stays flat and legible.

**No checkpointer by design.** Session memory lives in the
[`Conversation`](conversation.md) facade, which threads state from turn to turn. The state
holds domain Pydantic models (ticket drafts, tickets); keeping them in process memory rather
than serialising through a LangGraph checkpointer keeps the typed state intact (LangGraph's
in-memory saver warns on deserialising unregistered types) and makes the graph a trivially
testable pure function.

## How it's verified

[`tests/test_graph.py`](../../../tests/test_graph.md) exercises the compiled graph end to
end through the `Conversation` facade.
