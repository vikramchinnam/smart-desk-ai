# `cli.py`

## Responsibility

The command-line entry point. Thin by design: it parses arguments, validates
configuration, wires the production adapters (OpenAI embeddings/chat + a persistent
ChromaDB index), and delegates.

## Commands

| Command | What it does |
|---|---|
| `smartdesk check` | validate configuration (`.env` / environment) |
| `smartdesk version` | print the installed version |
| `smartdesk ingest [--kb DIR]` | build the persistent index from the Knowledge Base |
| `smartdesk ask QUESTION…` | answer from the KB with Citations, or refuse |
| `smartdesk escalate --email --summary --description [--category --priority] [--yes]` | create a Support Ticket (HITL confirmation) |
| `smartdesk status --email EMAIL` | list the tickets raised by an email (scoped strictly to it) |
| `smartdesk chat` | interactive multi-turn conversation routing across all three flows |
| `smartdesk eval retrieval [--gold PATH]` | score dense retrieval: Hit@k / MRR |
| `smartdesk eval threshold [--gold PATH]` | sweep the escalation threshold T |

## Public interface (the seam)

- `main(argv=None) -> int` — the process entry point (returns an exit code); tested directly.
- `render_answer(result: AskResult) -> str` — format an answer with its sources, or the
  refusal.
- `render_reply(reply: Reply) -> str` — format a conversation turn's reply with its sources.

## Why it's shaped this way

Every data command calls `get_settings()` and bails out with a clear message **before**
building any OpenAI/Jira client — so a missing key fails fast locally instead of mid-request.
`main` takes `argv` so tests can drive it without a subprocess. Stdout is reconfigured to
UTF-8 so model output with non-ASCII characters doesn't crash on a legacy Windows console.
`chat` wires the production adapters into a [`Conversation`](agent/conversation.md) and loops
on stdin; the conversation object holds all session state, so the loop here stays trivial.

## How to use

```bash
smartdesk ingest
smartdesk ask "how do I reset my password?"
smartdesk chat          # multi-turn: ask, escalate (confirm with "yes"), check status
```

## How it's verified

[`tests/test_cli.py`](../../tests/test_cli.md) — help/`check`/`version` routing,
`render_answer`/`render_reply` formatting (text+sources vs none), the `chat` loop (echo,
blank-skip, `quit`/EOF exit) against a fake conversation, and that the data commands fail
fast without configuration (which also keeps the test suite from making a live network call).
