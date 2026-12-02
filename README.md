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

## Configuration

All secrets are read from environment variables (or a local `.env`); nothing is hard-coded.
`smartdesk check` fails fast with a clear message listing any missing required keys. See
[`.env.example`](.env.example) for the full list.
