"""Assemble the LangGraph that orchestrates SmartDesk's flows (spec §7.4).

The graph is a shallow hub-and-spoke: a single ``ingest`` node captures the session email
and decides the route, a conditional edge dispatches to exactly one capability node, and
that node ends the turn. Multi-turn behaviour (human-in-the-loop confirmation, ticket
selection, email capture) is carried by the ``pending`` field in the state, not by graph
topology — see :mod:`smartdesk.agent.nodes`.

Session memory lives in the :class:`~smartdesk.agent.conversation.Conversation` facade,
which threads state from one turn to the next, rather than in a LangGraph checkpointer:
the state holds domain Pydantic models (drafts, tickets) that are kept in process memory
and never serialised, keeping the typed state intact and the flow trivially testable.
"""

from collections.abc import Hashable

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from smartdesk.agent.nodes import AgentDeps, AgentNodes, ConversationState
from smartdesk.agent.trace import TraceRecorder

# Route label (set by AgentNodes.ingest) -> node name. The capability labels match
# smartdesk.agent.intents.Intent values; "confirm"/"select" are the pending follow-ups.
_ROUTES: dict[Hashable, str] = {
    "answer": "answer",
    "escalate": "escalate",
    "status": "status",
    "smalltalk": "smalltalk",
    "out_of_scope": "out_of_scope",
    "confirm": "confirm",
    "select": "select",
    "decline_offer": "decline_offer",
    "reply": "reply",
    "confirm_reply": "confirm_reply",
}


def build_graph(
    deps: AgentDeps, recorder: TraceRecorder | None = None
) -> CompiledStateGraph[ConversationState]:
    """Compile the conversation graph wired to ``deps``.

    The returned graph is pure over its input state: given a turn's state in, it returns the
    next state out. The caller persists that state across turns (see ``Conversation``).
    With a ``recorder``, the route chosen for each turn is recorded on it.
    """
    nodes = AgentNodes(deps)

    def route(state: ConversationState) -> str:
        chosen = nodes.route(state)
        if recorder is not None:
            recorder.record("router", "route", chosen)
        return chosen

    builder: StateGraph[ConversationState] = StateGraph(ConversationState)

    builder.add_node("ingest", nodes.ingest)
    builder.add_node("answer", nodes.answer)
    builder.add_node("escalate", nodes.escalate)
    builder.add_node("confirm", nodes.confirm)
    builder.add_node("status", nodes.status)
    builder.add_node("select", nodes.select)
    builder.add_node("decline_offer", nodes.decline_offer)
    builder.add_node("reply", nodes.reply)
    builder.add_node("confirm_reply", nodes.confirm_reply)
    builder.add_node("smalltalk", nodes.smalltalk)
    builder.add_node("out_of_scope", nodes.out_of_scope)

    builder.add_edge(START, "ingest")
    builder.add_conditional_edges("ingest", route, _ROUTES)
    for node in _ROUTES.values():  # every capability node ends the turn
        builder.add_edge(node, END)

    return builder.compile()
