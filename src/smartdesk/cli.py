"""Command-line entry point for SmartDesk AI.

Thin by design: it parses arguments, validates configuration, wires the production
adapters (OpenAI embeddings/chat + a persistent ChromaDB index), and delegates. It
exposes ``check``, ``version``, ``ingest`` (build the index from the knowledge base),
and ``ask`` (answer a question with citations, or refuse). Later slices add ticket
creation, status, and the LangGraph conversation.
"""

import argparse
import sys

from smartdesk import __version__
from smartdesk.agent.answer import AskResult, OpenAIAnswerer, answer_question
from smartdesk.config import ConfigError, Settings, get_settings
from smartdesk.ingestion.embed import OpenAIEmbedder
from smartdesk.ingestion.index import ChromaIndex
from smartdesk.ingestion.pipeline import ingest_kb
from smartdesk.retrieval.dense import DenseRetriever

_DEFAULT_KB = "kb"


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
    return parser


def render_answer(result: AskResult) -> str:
    """Format an :class:`AskResult` for the terminal: answer plus sources, or the refusal."""
    if not result.answered:
        return result.answer
    lines = [result.answer, "", "Sources:"]
    for citation in result.citations:
        where = citation.title
        if citation.section:
            where += f" > {citation.section}"
        lines.append(f"  - {where} ({citation.doc_id})")
    return "\n".join(lines)


def _check() -> int:
    try:
        settings = get_settings()
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"OK — configuration valid (model={settings.openai_model}).")
    return 0


def _ingest(settings: Settings, kb_dir: str) -> int:
    embedder = OpenAIEmbedder(settings.openai_api_key, settings.embedding_model)
    index = ChromaIndex.persistent(settings.chroma_path)
    indexed = ingest_kb(kb_dir, embedder=embedder, index=index)
    print(f"Indexed {indexed} chunks from {kb_dir!r} into {settings.chroma_path!r}.")
    return 0


def _ask(settings: Settings, question: str) -> int:
    embedder = OpenAIEmbedder(settings.openai_api_key, settings.embedding_model)
    index = ChromaIndex.persistent(settings.chroma_path)
    retriever = DenseRetriever(embedder=embedder, index=index)
    answerer = OpenAIAnswerer(settings.openai_api_key, settings.openai_model)
    result = answer_question(question, retriever, answerer)
    print(render_answer(result))
    return 0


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
    if args.command in ("ingest", "ask"):
        try:
            settings = get_settings()
        except ConfigError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        if args.command == "ingest":
            return _ingest(settings, args.kb)
        return _ask(settings, " ".join(args.question))

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
