# SmartDesk AI

First-line IT/HR help desk agent for the fictional **NovaTech Solutions**. It answers
employee questions from a curated knowledge base (grounded RAG with citations), escalates
what it cannot answer by creating Jira tickets (human-in-the-loop), and lets employees
check the status of their own tickets.

See [`docs/spec.md`](docs/spec.md) for the full build spec and [`GLOSSARY.md`](GLOSSARY.md)
for domain vocabulary.

## Toolchain

- [uv](https://docs.astral.sh/uv/) — environment + dependency management
- [ruff](https://docs.astral.sh/ruff/) — linting + formatting
- [mypy](https://mypy-lang.org/) — type checking (pydantic plugin)
- [pytest](https://docs.pytest.org/) — tests

## Quickstart

```bash
uv venv --python 3.12
uv pip install -e ".[dev]"
cp .env.example .env   # then fill in OPENAI_API_KEY and JIRA_* values

uv run smartdesk check     # validate configuration
uv run pytest              # run tests
uv run ruff check          # lint
uv run mypy src            # type-check
```

## Knowledge base & RAG

The seed knowledge base lives in [`kb/`](kb/) as Markdown documents — one per topic across
the IT, HR, Onboarding, and Payroll domains — each carrying a small `---` front-matter
block (`doc_id`, `title`, `domain`, `doc_type`) so every retrieved chunk is citable. Some
topics (e.g. office parking, monitor faults) are deliberately omitted so refusal/escalation
is testable.

```bash
uv run smartdesk ingest                      # parse -> chunk -> embed -> index into ChromaDB
uv run smartdesk ask "how do I reset my password?"   # grounded answer with sources
uv run smartdesk ask "where do I park?"              # refuses: not in the knowledge base
```

`ingest` builds a persistent Chroma index at `CHROMA_PATH` (default `./.chroma`). `ask`
retrieves the nearest chunks and either answers **only** from them, with citations, or
replies "I do not have enough information…" and offers a ticket — it never fabricates.
Grounding is gated twice: a retrieval-score threshold and the model's own self-assessment
(see [`docs/spec.md`](docs/spec.md) §6–7).

## Configuration

All secrets are read from environment variables (or a local `.env`); nothing is hard-coded.
`smartdesk check` fails fast with a clear message listing any missing required keys. See
[`.env.example`](.env.example) for the full list.
