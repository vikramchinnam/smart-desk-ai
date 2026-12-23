"""Command-line entry point for SmartDesk AI.

Thin by design: it parses arguments, validates configuration, wires the production
adapters (OpenAI embeddings/chat + a persistent ChromaDB index), and delegates. It
exposes ``check``, ``version``, ``ingest`` (build the index from the knowledge base),
``ask`` (answer a question with citations, or refuse), ``escalate`` (create a support
ticket, human-in-the-loop), ``status`` (list the tickets raised by an email, scoped
strictly to it), ``eval`` (``retrieval`` scores a retriever tier — dense / sparse / hybrid /
rerank — against the gold set; ``threshold`` sweeps the escalation threshold T;
``generation`` scores answer quality with Ragas and versions the run), ``chat``
(the multi-turn LangGraph conversation that routes across all three flows), and ``serve``
(run the FastAPI backend
that exposes that same conversation over HTTP for the Streamlit UI).
"""

import argparse
import sys
from pathlib import Path

from smartdesk import __version__
from smartdesk.agent.answer import (
    DEFAULT_K,
    DEFAULT_MIN_SCORE,
    AskResult,
    OpenAIAnswerer,
    answer_question,
)
from smartdesk.agent.conversation import Conversation, Reply
from smartdesk.agent.escalate import confirm_and_create
from smartdesk.agent.intents import OpenAIIntentClassifier
from smartdesk.agent.status import lookup_tickets, render_status
from smartdesk.config import ConfigError, Settings, get_settings
from smartdesk.eval.demo_prompts import check_demo_prompts, check_routes, format_routes
from smartdesk.eval.demo_prompts import format_report as format_demo_report
from smartdesk.eval.generation import (
    GenerationReport,
    RagasEvaluator,
    RunConfig,
    evaluate_generation,
)
from smartdesk.eval.generation import format_report as format_generation_report
from smartdesk.eval.generation import record_run as record_generation_run
from smartdesk.eval.gold import GoldSetError, load_gold_set
from smartdesk.eval.retrieval import Retriever, evaluate_retrieval, format_report
from smartdesk.eval.threshold import evaluate_threshold
from smartdesk.eval.threshold import format_report as format_threshold_report
from smartdesk.ingestion.embed import OpenAIEmbedder
from smartdesk.ingestion.index import ChromaIndex
from smartdesk.ingestion.pipeline import ingest_kb
from smartdesk.models import Category, Citation, Priority, TicketDraft
from smartdesk.resilience import ServiceError
from smartdesk.retrieval.dense import DenseRetriever
from smartdesk.retrieval.hybrid import HybridRetriever
from smartdesk.retrieval.rerank import LexicalReranker, RerankRetriever
from smartdesk.retrieval.sparse import SparseRetriever
from smartdesk.ticketing.email_map import EmailTicketMap
from smartdesk.ui.demo_prompts import DEFAULT_PATH as _DEFAULT_DEMO_PROMPTS
from smartdesk.ui.demo_prompts import DemoPromptsError, load_demo_prompts
from smartdesk.wiring import (
    build_answer_cache,
    build_conversation,
    build_retriever,
    build_ticketing,
)

_DEFAULT_KB = "kb"
_DEFAULT_GOLD = "eval/gold_set.json"
_DEFAULT_GENERATION_SCORES = "eval/generation_scores.json"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="smartdesk",
        description="SmartDesk AI — first-line IT/HR help desk agent.",
    )
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("check", help="Validate configuration (.env / environment).")
    sub.add_parser("version", help="Print the installed version.")

    ingest = sub.add_parser("ingest", help="Build the persistent index from the knowledge base.")
    ingest.add_argument(
        "--kb",
        default=_DEFAULT_KB,
        help=f"Knowledge-base directory (default: {_DEFAULT_KB}).",
    )

    ask = sub.add_parser("ask", help="Answer a question from the knowledge base, with citations.")
    ask.add_argument("question", nargs="+", help="The question to answer.")

    escalate = sub.add_parser(
        "escalate", help="Create a support ticket (shown for confirmation before creation)."
    )
    escalate.add_argument("--email", required=True, help="Reporter email (self-asserted).")
    escalate.add_argument("--summary", required=True, help="One-line ticket summary.")
    escalate.add_argument("--description", required=True, help="Full description of the issue.")
    escalate.add_argument(
        "--category", choices=[c.value for c in Category], help="IT or HR (optional)."
    )
    escalate.add_argument(
        "--priority", choices=[p.value for p in Priority], help="Priority (optional)."
    )
    escalate.add_argument(
        "--yes", action="store_true", help="Confirm non-interactively (skip the y/n prompt)."
    )

    status = sub.add_parser(
        "status", help="List the tickets raised by an email (scoped strictly to that email)."
    )
    status.add_argument("--email", required=True, help="Reporter email (self-asserted).")

    sub.add_parser(
        "chat", help="Start an interactive multi-turn conversation (routes across all flows)."
    )

    serve = sub.add_parser("serve", help="Run the FastAPI backend that serves the agent over HTTP.")
    serve.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1).")
    serve.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000).")

    evaluate = sub.add_parser("eval", help="Run an evaluation against the gold set.")
    eval_sub = evaluate.add_subparsers(dest="eval_command")
    retrieval = eval_sub.add_parser(
        "retrieval", help="Score dense retrieval: Hit@k and MRR per category and overall."
    )
    retrieval.add_argument(
        "--gold",
        default=_DEFAULT_GOLD,
        help=f"Gold-set JSON file (default: {_DEFAULT_GOLD}).",
    )
    retrieval.add_argument(
        "--retriever",
        choices=["dense", "sparse", "hybrid", "rerank"],
        default="dense",
        help="Retriever tier to score for the §6.2 ladder (default: dense, the control).",
    )
    threshold = eval_sub.add_parser(
        "threshold",
        help="Sweep the escalation threshold T: precision/recall/hallucination/over-escalation.",
    )
    threshold.add_argument(
        "--gold",
        default=_DEFAULT_GOLD,
        help=f"Gold-set JSON file (default: {_DEFAULT_GOLD}).",
    )
    threshold.add_argument(
        "--retriever",
        choices=["dense", "sparse", "hybrid", "rerank"],
        default="hybrid",
        help="Retriever tier to tune T on (default: hybrid, the retained production tier).",
    )
    generation = eval_sub.add_parser(
        "generation",
        help="Score answer quality with Ragas: faithfulness, relevance, context prec/recall.",
    )
    generation.add_argument(
        "--gold",
        default=_DEFAULT_GOLD,
        help=f"Gold-set JSON file (default: {_DEFAULT_GOLD}).",
    )
    generation.add_argument(
        "--retriever",
        choices=["dense", "sparse", "hybrid", "rerank"],
        default="hybrid",
        help="Retriever tier to score on (default: hybrid, the retained production tier).",
    )
    generation.add_argument(
        "--out",
        default=_DEFAULT_GENERATION_SCORES,
        help=f"Versioned scores log to append to (default: {_DEFAULT_GENERATION_SCORES}).",
    )
    generation.add_argument(
        "--no-record",
        action="store_true",
        help="Print scores without appending a run to the versioned log.",
    )
    demo = eval_sub.add_parser(
        "demo-prompts",
        help="Check the console's demo prompts still do what their notes promise.",
    )
    demo.add_argument(
        "--file",
        default=str(_DEFAULT_DEMO_PROMPTS),
        help="Demo-prompts JSON file (default: the one the console uses).",
    )
    return parser


def _render_sources(citations: list[Citation]) -> list[str]:
    """Render citations as the "Sources:" block lines (empty if there are none)."""
    if not citations:
        return []
    lines = ["", "Sources:"]
    for citation in citations:
        where = citation.title
        if citation.section:
            where += f" > {citation.section}"
        lines.append(f"  - {where} ({citation.doc_id})")
    return lines


def render_answer(result: AskResult) -> str:
    """Format an :class:`AskResult` for the terminal: answer plus sources, or the refusal."""
    if not result.answered:
        return result.answer
    return "\n".join([result.answer, *_render_sources(result.citations)])


def render_reply(reply: Reply) -> str:
    """Format a conversation :class:`Reply`: its text plus any sources."""
    return "\n".join([reply.text, *_render_sources(reply.citations)])


def _check() -> int:
    try:
        settings = get_settings()
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(
        f"OK — configuration valid (model={settings.openai_model}, "
        f"ticketing={settings.ticketing_backend})."
    )
    return 0


def _ingest(settings: Settings, kb_dir: str) -> int:
    embedder = OpenAIEmbedder(
        settings.openai_api_key, settings.embedding_model, timeout=settings.openai_timeout_seconds
    )
    index = ChromaIndex.persistent(settings.chroma_path)
    indexed = ingest_kb(kb_dir, embedder=embedder, index=index)
    print(f"Indexed {indexed} chunks from {kb_dir!r} into {settings.chroma_path!r}.")
    return 0


def _ask(settings: Settings, question: str) -> int:
    embedder = OpenAIEmbedder(
        settings.openai_api_key, settings.embedding_model, timeout=settings.openai_timeout_seconds
    )
    index = ChromaIndex.persistent(settings.chroma_path)
    retriever = _build_retriever("hybrid", embedder, index)
    answerer = OpenAIAnswerer(
        settings.openai_api_key, settings.openai_model, timeout=settings.openai_timeout_seconds
    )
    result = answer_question(question, retriever, answerer)
    print(render_answer(result))
    return 0


def _prompt_confirm(draft_text: str) -> bool:
    """Show the draft and read a y/n answer; anything but an explicit yes declines."""
    print(draft_text)
    try:
        reply = input("Create this ticket? [y/N] ")
    except (EOFError, OSError):
        # No readable stdin (closed pipe / non-interactive): a confirmation gate must
        # default to "no" rather than create a ticket nobody approved.
        return False
    return reply.strip().lower() in ("y", "yes")


def _escalate(settings: Settings, args: argparse.Namespace) -> int:
    try:
        draft = TicketDraft(
            email=args.email,
            summary=args.summary,
            description=args.description,
            category=Category(args.category) if args.category else None,
            priority=Priority(args.priority) if args.priority else None,
        )
    except ValueError as exc:
        print(f"Invalid ticket: {exc}", file=sys.stderr)
        return 1
    port = build_ticketing(settings)
    email_map = EmailTicketMap(settings.ticket_map_path)
    confirm = (lambda text: True) if args.yes else _prompt_confirm
    ticket = confirm_and_create(draft, port, email_map, confirm)
    if ticket is None:
        print("Cancelled — no ticket was created.")
        return 0
    link = f" ({ticket.url})" if ticket.url else ""
    print(f"Created ticket {ticket.id}{link}.")
    return 0


def _status(settings: Settings, email: str) -> int:
    port = build_ticketing(settings)
    tickets = lookup_tickets(email, port)
    print(render_status(email, tickets))
    return 0


def _build_conversation(settings: Settings) -> Conversation:
    """Wire the production adapters into a multi-turn :class:`Conversation`."""
    return build_conversation(settings, answer_cache=build_answer_cache(settings))


def _chat(settings: Settings) -> int:
    """Run the interactive conversation loop until EOF or an exit command."""
    conversation = _build_conversation(settings)
    print("SmartDesk — type your question, or 'quit' to exit.\n")
    while True:
        try:
            message = input("you> ")
        except EOFError:
            break
        if message.strip().lower() in ("quit", "exit"):
            break
        if not message.strip():
            continue
        print(render_reply(conversation.send(message)) + "\n")
    print("\nGoodbye.")
    return 0


def _serve(host: str, port: int) -> int:
    """Launch the FastAPI backend with uvicorn.

    The app loads configuration lazily on the first request (see :mod:`smartdesk.api.main`),
    so the server boots without an API key and reports a misconfiguration on first use.
    """
    import uvicorn

    print(f"Serving SmartDesk AI on http://{host}:{port} (Ctrl-C to stop).")
    uvicorn.run("smartdesk.api.main:app", host=host, port=port)
    return 0


_RETRIEVER_TITLES = {
    "dense": "Dense retrieval baseline",
    "sparse": "Sparse (BM25) retrieval",
    "hybrid": "Hybrid (dense + BM25, RRF) retrieval",
    "rerank": "Hybrid + cross-encoder re-ranker",
}


def _build_retriever(name: str, embedder: OpenAIEmbedder, index: ChromaIndex) -> Retriever:
    """Assemble the retriever tier named on the command line (dense / sparse / hybrid / rerank)."""
    dense = DenseRetriever(embedder=embedder, index=index)
    if name == "dense":
        return dense
    sparse = SparseRetriever(index.all_chunks())
    if name == "sparse":
        return sparse
    hybrid = HybridRetriever(dense, sparse)
    if name == "hybrid":
        return hybrid
    return RerankRetriever(hybrid, LexicalReranker())


def _eval_retrieval(settings: Settings, gold_path: str, retriever_name: str) -> int:
    try:
        questions = load_gold_set(gold_path)
    except GoldSetError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    embedder = OpenAIEmbedder(
        settings.openai_api_key, settings.embedding_model, timeout=settings.openai_timeout_seconds
    )
    index = ChromaIndex.persistent(settings.chroma_path)
    retriever = _build_retriever(retriever_name, embedder, index)
    report = evaluate_retrieval(questions, retriever)
    print(format_report(report, title=_RETRIEVER_TITLES[retriever_name]))
    return 0


def _eval_threshold(settings: Settings, gold_path: str, retriever_name: str) -> int:
    try:
        questions = load_gold_set(gold_path)
    except GoldSetError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    embedder = OpenAIEmbedder(
        settings.openai_api_key, settings.embedding_model, timeout=settings.openai_timeout_seconds
    )
    index = ChromaIndex.persistent(settings.chroma_path)
    retriever = _build_retriever(retriever_name, embedder, index)
    report = evaluate_threshold(questions, retriever)
    print(format_threshold_report(report))
    return 0


def _eval_demo_prompts(settings: Settings, path: str) -> int:
    """Route every demo prompt, then search it in each mode it makes a claim about; exit 1
    if any route or claim fails."""
    try:
        groups = load_demo_prompts(Path(path))
    except DemoPromptsError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    embedder = OpenAIEmbedder(
        settings.openai_api_key, settings.embedding_model, timeout=settings.openai_timeout_seconds
    )
    index = ChromaIndex.persistent(settings.chroma_path)
    dense = DenseRetriever(embedder=embedder, index=index)
    classifier = OpenAIIntentClassifier(
        settings.openai_api_key, settings.openai_model, timeout=settings.openai_timeout_seconds
    )
    routes = check_routes(groups, classifier)
    checks = check_demo_prompts(groups, build_retriever("hybrid", dense, index.all_chunks()))
    print(format_routes(routes))
    print()
    print(format_demo_report(checks))
    return 0 if all(r.passed for r in routes) and all(c.passed for c in checks) else 1


def _eval_generation(settings: Settings, args: argparse.Namespace) -> int:
    from datetime import date

    try:
        questions = load_gold_set(args.gold)
    except GoldSetError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    embedder = OpenAIEmbedder(
        settings.openai_api_key, settings.embedding_model, timeout=settings.openai_timeout_seconds
    )
    index = ChromaIndex.persistent(settings.chroma_path)
    retriever = _build_retriever(args.retriever, embedder, index)
    answerer = OpenAIAnswerer(
        settings.openai_api_key, settings.openai_model, timeout=settings.openai_timeout_seconds
    )
    evaluator = RagasEvaluator(
        settings.openai_api_key, settings.openai_model, settings.embedding_model
    )
    scores = evaluate_generation(questions, retriever, answerer, evaluator)
    report = GenerationReport(
        config=RunConfig(
            retriever=args.retriever,
            answer_model=settings.openai_model,
            embedding_model=settings.embedding_model,
            gold_path=args.gold,
            date=date.today().isoformat(),
            k=DEFAULT_K,
            min_score=DEFAULT_MIN_SCORE,
        ),
        scores=scores,
    )
    print(format_generation_report(report))
    if not args.no_record:
        record_generation_run(report, args.out)
        print(f"\nRecorded run to {args.out}.")
    return 0


def _dispatch(settings: Settings, args: argparse.Namespace) -> int:
    """Run the resolved subcommand. Raises :class:`ServiceError` on a backend outage."""
    if args.command == "ingest":
        return _ingest(settings, args.kb)
    if args.command == "ask":
        return _ask(settings, " ".join(args.question))
    if args.command == "escalate":
        return _escalate(settings, args)
    if args.command == "status":
        return _status(settings, args.email)
    if args.command == "chat":
        return _chat(settings)
    if args.eval_command == "threshold":
        return _eval_threshold(settings, args.gold, args.retriever)
    if args.eval_command == "generation":
        return _eval_generation(settings, args)
    if args.eval_command == "demo-prompts":
        return _eval_demo_prompts(settings, args.file)
    return _eval_retrieval(settings, args.gold, args.retriever)


def main(argv: list[str] | None = None) -> int:
    """Run the CLI. Returns a process exit code."""
    # Answers may contain non-ASCII text (e.g. smart quotes from the model); emit UTF-8
    # rather than crash on a legacy Windows console code page.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "version":
        print(__version__)
        return 0
    if args.command == "check":
        return _check()
    if args.command == "serve":
        return _serve(args.host, args.port)
    if args.command == "eval" and args.eval_command is None:
        print(
            "usage: smartdesk eval {retrieval,threshold,generation,demo-prompts} [--gold PATH]",
            file=sys.stderr,
        )
        return 2
    if args.command in ("ingest", "ask", "escalate", "status", "chat", "eval"):
        try:
            settings = get_settings()
        except ConfigError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        try:
            return _dispatch(settings, args)
        except ServiceError as exc:
            # A backend (the assistant model or the ticketing system) is unreachable even
            # after retries. Report the polite message and exit non-zero rather than dump a
            # traceback (spec §10). `chat` handles its own degradation per turn, so it does
            # not reach here.
            print(exc.user_message, file=sys.stderr)
            return 1

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
