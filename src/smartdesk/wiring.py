"""Production wiring: build a live :class:`~smartdesk.agent.conversation.Conversation`.

This is the one place that binds SmartDesk's abstract seams to their production adapters —
OpenAI embeddings/chat, a persistent ChromaDB index, and the Jira ticketing port. Every
front door (the ``chat`` CLI, the FastAPI backend) wires its conversation through here, so
there is a single, consistent assembly of the agent and no adapter choice is duplicated.

The agent itself depends only on the abstract ports (see :class:`~smartdesk.agent.nodes.
AgentDeps`); tests inject fakes and never reach this module.
"""

from smartdesk.agent.answer import OpenAIAnswerer
from smartdesk.agent.conversation import Conversation
from smartdesk.agent.intents import OpenAIIntentClassifier
from smartdesk.agent.nodes import AgentDeps
from smartdesk.config import Settings
from smartdesk.ingestion.embed import OpenAIEmbedder
from smartdesk.ingestion.index import ChromaIndex
from smartdesk.retrieval.dense import DenseRetriever
from smartdesk.ticketing.email_map import EmailTicketMap
from smartdesk.ticketing.jira_adapter import JiraAdapter


def build_conversation(settings: Settings) -> Conversation:
    """Wire the production adapters into a multi-turn :class:`Conversation`."""
    embedder = OpenAIEmbedder(settings.openai_api_key, settings.embedding_model)
    index = ChromaIndex.persistent(settings.chroma_path)
    deps = AgentDeps(
        retriever=DenseRetriever(embedder=embedder, index=index),
        answerer=OpenAIAnswerer(settings.openai_api_key, settings.openai_model),
        port=JiraAdapter(
            settings.jira_base_url,
            settings.jira_email,
            settings.jira_api_token,
            settings.jira_project_key,
        ),
        email_map=EmailTicketMap(settings.ticket_map_path),
        classifier=OpenAIIntentClassifier(settings.openai_api_key, settings.openai_model),
    )
    return Conversation(deps)
