"""Production wiring: build a live :class:`~smartdesk.agent.conversation.Conversation`.

This is the one place that binds SmartDesk's abstract seams to their production adapters —
OpenAI embeddings/chat, a persistent ChromaDB index, and the Jira ticketing port. Every
front door (the ``chat`` CLI, the FastAPI backend) wires its conversation through here, so
there is a single, consistent assembly of the agent and no adapter choice is duplicated.

The agent itself depends only on the abstract ports (see :class:`~smartdesk.agent.nodes.
AgentDeps`); tests inject fakes and never reach this module.
"""

from typing import Literal

from smartdesk.agent.answer import OpenAIAnswerer
from smartdesk.agent.cache import AnswerCache, AnswerStore
from smartdesk.agent.conversation import Conversation
from smartdesk.agent.drafter import OpenAITicketDrafter
from smartdesk.agent.intents import OpenAIIntentClassifier
from smartdesk.agent.nodes import AgentDeps
from smartdesk.config import Settings
from smartdesk.ingestion.embed import OpenAIEmbedder
from smartdesk.ingestion.index import ChromaIndex
from smartdesk.models import ChunkMetadata
from smartdesk.retrieval.dense import DenseRetriever
from smartdesk.retrieval.hybrid import HybridRetriever
from smartdesk.retrieval.sparse import SparseRetriever
from smartdesk.retrieval.switch import SwitchableRetriever
from smartdesk.ticketing.email_map import EmailTicketMap
from smartdesk.ticketing.fake_adapter import FakeTicketing
from smartdesk.ticketing.jira_adapter import JiraAdapter
from smartdesk.ticketing.port import TicketingPort


def build_ticketing(settings: Settings) -> TicketingPort:
    """The ticketing adapter for the configured backend (spec §7.2, §10).

    ``jira`` (the default) is the production Jira Cloud adapter; ``fake`` is the in-memory
    stand-in, so the whole agent runs end to end without Jira credentials. Selecting it is a
    deliberate, documented fallback for demos and offline trials, not a silent degradation.
    """
    if settings.ticketing_backend == "fake":
        return FakeTicketing(project_key=settings.jira_project_key)
    return JiraAdapter(
        settings.jira_base_url,
        settings.jira_email,
        settings.jira_api_token,
        settings.jira_project_key,
    )


def build_retriever(
    mode: Literal["hybrid", "dense"],
    dense: DenseRetriever,
    corpus: list[tuple[str, ChunkMetadata]],
) -> SwitchableRetriever:
    """The live app's retriever: switchable per turn between dense, BM25 (over ``corpus``),
    hybrid and compare, starting in ``mode`` (the ``RETRIEVER`` setting)."""
    sparse = SparseRetriever(corpus)
    return SwitchableRetriever(dense, sparse, HybridRetriever(dense, sparse), mode=mode)


def build_answer_cache(settings: Settings) -> AnswerCache | None:
    """The answer cache the settings ask for, or None when it is turned off (TTL 0)."""
    if settings.answer_cache_ttl_seconds <= 0:
        return None
    return AnswerCache(
        ttl_seconds=settings.answer_cache_ttl_seconds,
        max_entries=settings.answer_cache_max_entries,
    )


def build_conversation(
    settings: Settings, *, answer_cache: AnswerStore | None = None
) -> Conversation:
    """Wire the production adapters into a multi-turn :class:`Conversation`.

    The retriever is the hybrid (dense + BM25, RRF): the T11 ladder (eval/BASELINE.md)
    shows it strictly dominates the dense baseline on this corpus — perfect Hit@1/MRR@1
    across every category — so it is the retained production tier. The T12 cross-encoder
    re-ranker was measured on top of it and **dropped**: with the hybrid already perfect it
    only regressed the gold set, so it is not wired here (see eval/BASELINE.md). T is
    unchanged at 0.40 (re-fit on the hybrid confirms the same operating point;
    eval/THRESHOLD.md).

    ``answer_cache`` is shared by the caller (the API passes one cache to every session);
    None means no caching.
    """
    embedder = OpenAIEmbedder(
        settings.openai_api_key, settings.embedding_model, timeout=settings.openai_timeout_seconds
    )
    index = ChromaIndex.persistent(settings.chroma_path)
    dense = DenseRetriever(embedder=embedder, index=index)
    retriever = build_retriever(settings.retriever, dense, index.all_chunks())
    deps = AgentDeps(
        retriever=retriever,
        answerer=OpenAIAnswerer(
            settings.openai_api_key, settings.openai_model, timeout=settings.openai_timeout_seconds
        ),
        port=build_ticketing(settings),
        email_map=EmailTicketMap(settings.ticket_map_path),
        classifier=OpenAIIntentClassifier(
            settings.openai_api_key, settings.openai_model, timeout=settings.openai_timeout_seconds
        ),
        answer_cache=answer_cache,
        drafter=OpenAITicketDrafter(
            settings.openai_api_key, settings.openai_model, timeout=settings.openai_timeout_seconds
        ),
    )
    return Conversation(deps)
