# SmartDesk AI — demo walkthrough

A turnkey, copy-pasteable script for the demo recording. It exercises all three flows —
**KB answer with citations**, **escalation with human-in-the-loop**, and **status lookup** —
through both the CLI and the web UI, and finishes with the robustness behaviour.

It runs end to end with **no Jira account**: set `TICKETING_BACKEND=fake` to use the
in-memory ticketing adapter. Only an OpenAI API key is required.

## 0. Setup (clone → install → run)

```bash
git clone https://github.com/vikramchinnam/smart-desk-ai.git
cd smart-desk-ai
uv venv --python 3.12
uv pip install -e ".[dev]"

cp .env.example .env
# Edit .env: set OPENAI_API_KEY, and set TICKETING_BACKEND=fake so no Jira is needed.

uv run smartdesk check     # -> OK — configuration valid (model=gpt-4o-mini, ticketing=fake).
uv run smartdesk ingest    # parse -> chunk -> embed -> index the KB into ChromaDB
```

> For the full Jira-backed demo instead, leave `TICKETING_BACKEND=jira` (the default) and
> fill in the `JIRA_*` keys; every command below is identical.

**Recording checklist** (spec §10 asks for a 3–5 min video covering all three flows):

1. `smartdesk check` + `smartdesk ingest` (shows setup works).
2. Flow 1 — a grounded answer **and** a refusal (§1 below).
3. Flow 2 — escalation with the human-in-the-loop confirmation (§2).
4. Flow 3 — status lookup scoped to the reporter (§3).
5. The same three flows in the browser UI (§4).
6. Optional: the graceful-degradation behaviour (§5).

---

## 1. Flow 1 — knowledge-base answer with citations

A question the KB covers is answered **only** from retrieved context, with sources:

```bash
uv run smartdesk ask "how do I reset my password?"
```

```
To reset your password, open the self-service portal ... [1]
...
Sources:
  - Password Reset > Reset (it-password-reset)
```

A question deliberately outside the KB (see [`kb/GAPS.md`](../kb/GAPS.md)) is **refused** —
never fabricated — and a ticket is offered:

```bash
uv run smartdesk ask "where do I park at the office?"
```

```
I do not have enough information to answer that from the knowledge base.
Would you like me to raise a support ticket so a human can help?
```

## 2. Flow 2 — escalation (human-in-the-loop ticket creation)

The multi-turn chat is the best thing to record: it captures the email once, drafts the
ticket, and creates it **only** after an explicit "yes".

```bash
uv run smartdesk chat
```

```
you> my monitor keeps flickering, I need help
SmartDesk> I can raise a support ticket for that. What's your email address ...?
you> dana@novatech.example
SmartDesk> I'll raise this support ticket:
             Reporter:    dana@novatech.example
             Summary:     my monitor keeps flickering, I need help
             Description: my monitor keeps flickering, I need help
           Shall I go ahead and create this ticket? (yes/no)
you> yes
SmartDesk> Done — I've created ticket SD-1 (https://novatech.example/browse/SD-1).
           You can ask me for its status any time.
```

The one-shot CLI form shows the same human-in-the-loop gate (`--yes` skips the prompt):

```bash
uv run smartdesk escalate \
  --email dana@novatech.example \
  --summary "Monitor flickering" \
  --description "Screen flickers intermittently since this morning." \
  --category IT --priority High
# shows the draft, then: Create this ticket? [y/N]
```

## 3. Flow 3 — ticket status (scoped to the reporter)

Continue the same `chat` session (the email is remembered):

```
you> what's the status of my tickets?
SmartDesk> Here's your ticket:
           SD-1 — Open: my monitor keeps flickering, I need help
             Link: https://novatech.example/browse/SD-1
```

A different email sees nothing, and the reply never discloses whether an address exists
(spec §9). The CLI form:

```bash
uv run smartdesk status --email dana@novatech.example
```

> With `TICKETING_BACKEND=fake`, tickets live only in the running process, so create and
> check in the **same** `chat`/`serve` session. The Jira backend persists them for real.

## 4. The same flows in the web UI

```bash
uv run smartdesk serve                                   # FastAPI backend on :8000
uv run streamlit run src/smartdesk/ui/streamlit_app.py   # chat client (separate terminal)
```

Open the Streamlit URL and run the three conversations from §1–§3 in the browser. The
backend wraps the very same `Conversation` object, so behaviour is identical; `GET /health`
and the interactive API docs at `/docs` are worth a quick pan for the recording.

## 5. Robustness (optional but compelling)

- **Graceful degradation.** With a deliberately invalid `OPENAI_API_KEY`, ask a question:
  instead of a traceback you get a polite *"I'm having trouble reaching the assistant
  service right now … please try again shortly"*, and the CLI exits non-zero. The same holds
  for a Jira outage on the ticketing flows.
- **No fabrication.** Re-run the refusal from §1 to show a KB miss becomes an explicit
  refusal + ticket offer, and try a greeting ("hi there") to show the deterministic canned
  reply that never calls the model.
