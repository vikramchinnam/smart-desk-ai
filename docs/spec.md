# SmartDesk AI — Build Spec

First-line IT/HR help desk agent for the fictional company **NovaTech Solutions**. Answers employee questions from a curated knowledge base (grounded RAG), escalates what it cannot answer by creating a Jira ticket (human-in-the-loop), and reports the status of tickets an employee has raised.

This spec is derived from `docs/agents/requirements.md` (the capstone brief) and the design decisions settled during grilling. It is written to be sliced into tracer-bullet tickets. See `GLOSSARY.md` for domain vocabulary.

## 1. Guiding principles

- **Evidence over defaults.** No capability is added "because it's good practice." The baseline is built and measured first; each improvement must prove its lift with numbers (see §6, retrieval ladder). A lever that doesn't move a metric is dropped, and that is reported as a result.
- **Grounded or escalate.** The agent answers only from retrieved knowledge-base content, with citations, or it refuses and offers a ticket. It never fabricates.
- **Seams over integrations.** External systems (Jira) sit behind a port/adapter so tests and eval run against an in-memory fake, and alternative backends (e.g. an MCP server) are drop-in later.
- **Validation by type.** Pydantic models enforce invariants (mandatory ticket fields, config presence) rather than relying on prompt behavior.
- **Demo over claim.** Every unit of work is *demoable*. It ships with a runnable demo a human reviewer can judge, the reviewer decides whether the demo is good before the work is "done," and the demo names **where in the architecture diagram it runs**. "Tests pass" is necessary, not sufficient (see §11).

## 2. Tech stack (settled)

| Concern | Choice |
|---|---|
| Language | Python |
| LLM | OpenAI `gpt-4o-mini` |
| Embeddings | OpenAI `text-embedding-3-small` |
| Vector store | ChromaDB (local, persistent) |
| Sparse retrieval (increment) | BM25 |
| Re-ranker (increment) | local cross-encoder (`bge-reranker-base`) |
| Orchestration | LangGraph |
| Models / validation | Pydantic + `pydantic-settings` |
| Backend | FastAPI |
| UI | Streamlit chat client (CLI path kept for tests/eval) |
| Ticketing | Jira Cloud REST, behind a `TicketingPort` adapter |
| Eval | Ragas + custom retrieval/threshold scripts |

**Deferred (not v1):** ownership verification (email-OTP / SSO — see §9), MCP-backed ticketing adapter, response caching, multi-agent IT/HR sub-agents, cross-session memory, deployment.

## 3. Proposed repository layout

```
smart-desk-ai/
├── README.md
├── .env.example
├── pyproject.toml
├── kb/                         # knowledge-base source docs (committed)
│   ├── it/  hr/  onboarding/  payroll/
├── src/smartdesk/
│   ├── config.py               # pydantic-settings; validates env at startup
│   ├── models.py               # Pydantic domain models
│   ├── ingestion/              # source → parse → chunk → embed → index
│   │   ├── parse.py  chunk.py  embed.py  index.py  pipeline.py
│   ├── retrieval/
│   │   ├── dense.py  sparse.py  hybrid.py  rerank.py  retriever.py
│   ├── agent/
│   │   ├── graph.py  nodes.py  prompts.py  intents.py
│   ├── ticketing/
│   │   ├── port.py  jira_adapter.py  fake_adapter.py  email_map.py
│   ├── api/main.py             # FastAPI
│   ├── ui/streamlit_app.py
│   └── cli.py
├── eval/
│   ├── gold_set.json
│   ├── retrieval_eval.py       # Hit@k, MRR
│   ├── threshold_eval.py       # T sweep → escalation precision/recall
│   └── generation_eval.py      # Ragas
├── tests/
└── docs/
    ├── spec.md  requirements.md  architecture.md (Mermaid)
```

## 4. Domain models (Pydantic)

- `ChunkMetadata` — `doc_id, title, domain (IT|HR|Onboarding|Payroll), doc_type (policy|procedure|table|faq), section, source`.
- `RetrievedChunk` — text + `ChunkMetadata` + score + rank.
- `Citation` — `doc_id, title, section`.
- `Employee` — `email`.
- `TicketDraft` — `email` (validated), `summary`, `description` (all mandatory), `category` (inferred IT|HR), `priority` (optional). Construction fails if a mandatory field is missing — this *is* the rubric-B "mandatory fields collected" guarantee.
- `Ticket` — `id, url, status, summary, comments[]`.
- `GoldQuestion` — `id, question, category, answerable: bool, relevant_doc_ids[], reference_answer`.

## 5. Knowledge base (rubric A — 25)

- **Company:** NovaTech Solutions (500-person SaaS). Author/adapt content to it.
- **Source strategy (Option C):** real HF dataset for the HR foundation (e.g. `strova-ai/hr-policies-qa-dataset`) + LLM-generated IT guides, reshaped to NovaTech.
- **Coverage:** ≥30 (target 40–60) entries across IT, HR, Onboarding, Payroll.
- **Deliberate gaps:** topics intentionally omitted (e.g. monitor flickering, office parking) so escalation is testable.
- **Format diversity (controlled):** Markdown (prose, procedures, MD tables) + JSON (Q&A pairs) + 2–3 PDFs. Every doc carries front-matter = `ChunkMetadata` fields.
- **Acceptance:** KB committed to `kb/`; spans 4 domains; ≥30 entries; ≥5 deliberate gaps documented; at least one doc of each `doc_type`.

## 6. Indexing & retrieval (rubric A)

### 6.1 Indexing pipeline — `source → parse → chunk → embed → index`
- **Parse:** Markdown/JSON natively; PDFs via `pymupdf`/`unstructured`.
- **Type-aware chunk router** (dispatch on `doc_type`):
  - `policy` → heading-aware recursive split, ~300–500 tokens, ~60-token overlap, section heading carried into chunk.
  - `procedure` → whole procedure as one chunk, no overlap (never split steps).
  - `table` → one self-contained sentence per row **and** a whole-table chunk.
  - `faq` → one chunk per Q&A pair; embed question+answer.
- Every chunk carries `doc_id` + `section` → directly citable, maps to doc-level relevance labels.
- **Embed/index:** `text-embedding-3-small` → ChromaDB (persistent).
- **Acceptance:** re-runnable ingestion script; each `doc_type` routed to its splitter; chunk count + metadata inspectable.

### 6.2 Retrieval ladder (evidence-driven — hybrid is NOT a default)
1. **Eval harness first** (§8.1) — the measuring instrument exists before any retrieval claim.
2. **Dense baseline** → measure Hit@k/MRR = the control.
3. **Diagnose** the baseline's misses to justify the next lever.
4. **Increment 1: + BM25** (hybrid fusion) → re-measure → record Δ.
5. **Increment 2: + cross-encoder re-ranker** → re-measure → record Δ.
6. **Report the ladder** (baseline → +BM25 → +rerank). Keep a lever only if its number earns it.
- **Acceptance:** results table for all three tiers; each increment's Δ recorded; retention decision justified by the numbers.

### 6.3 Grounding
- LLM answers **only** from retrieved chunks, returns citations, and says "I don't have enough information" when context is insufficient. No hallucinated answers.
- **Acceptance:** evaluator's KB questions answered with citations; non-KB questions refused/escalated, never fabricated.

## 7. Agent capabilities

### 7.1 Escalation logic (rubric A — confidence)
- **Combination:** retrieval-score threshold **T** + LLM self-assessment. Below T or self-assessed insufficient → escalate.
- **T is tuned by the threshold eval (§8.2)**, re-fit at each retrieval tier (dense first, re-ranker score once it lands).

### 7.2 Ticket creation — write (rubric B — 20)
- Collect `TicketDraft` (email, summary, description mandatory; category inferred; priority optional).
- **Mandatory HITL confirmation:** present the draft, create only on explicit "yes." Never create silently.
- On success: return ticket ID + link; persist `email→ticket_id` to the local SQLite map.
- Via `TicketingPort`; Jira REST in prod, in-memory fake in tests.
- **Acceptance:** external create succeeds; all mandatory fields present; confirmation enforced; ID/link returned.

### 7.3 Ticket status — read (rubric C — 15)
- Ask for email if unknown in session; look up tickets scoped **strictly** to that email (via the email map / Jira query).
- Multiple tickets → list briefly, let employee choose; show status + comments; none → clear message.
- **Access control (see §9):** the only read path is `list_tickets_for(email)`, filtered in code; no enumeration capability is exposed to the agent; the "none found" message must not disclose whether an email exists.
- **Acceptance:** status fetched via API; multi-ticket listing+selection; graceful no-ticket case; isolation holds (a prompt-injection attempt to list other users' tickets fails).

### 7.4 Orchestration & routing (rubric D — 15), LangGraph
- Intent routing across the three flows; smooth multi-turn (remembers email within session); greetings/small-talk/out-of-scope handled gracefully.
- **Acceptance:** correct routing on mixed-intent conversations; context retained across turns; out-of-scope handled.

## 8. Evaluation (bonus + underpins rubric A)

One `gold_set.json` (≥40 questions; ~10–15 unanswerable negatives) feeds three runnable evals. **Relevance labels are doc-level** (survive re-chunking).

- **8.1 Retrieval eval** — Hit@k and MRR per category + overall, at k∈{1,3,5,10}. Cheap, deterministic, run constantly while tuning. Produces the §6.2 ladder table.
- **8.2 Threshold eval** — sweep T; at each T compute escalation precision/recall/F1, **hallucination rate** (answered-when-should-escalate) and over-escalation rate; pick T from the curve. Re-run per retrieval tier.
- **8.3 Generation eval** — Ragas: faithfulness, answer-relevance, context precision/recall on the answerable set. Run periodically; versioned.

## 9. Security & authorization

The brief mandates **no authentication**: an employee is identified by an email typed into the conversation. That email is therefore **self-asserted**, which bounds what the system can promise.

**Trust boundary.** The LLM is an untrusted execution surface (subject to prompt injection). Authorization is therefore enforced **in code at the adapter/API layer, never in the system prompt.**

**Guarantees enforced in v1:**
- **Single-email query path.** The only read is `TicketingPort.list_tickets_for(email)`, filtered by exact reporter email in code. There is **no `list_all_tickets` / enumeration tool exposed to the agent** — so no prompt, injected or otherwise, can make it return another user's data.
- **No cross-user leakage.** Responses and errors never include tickets or identifiers outside the asserted email. The "no tickets found" path does not disclose whether an email exists.
- **Session-bound identity.** Status lookups are bound to the email established in the current session; changing identity requires explicit re-entry.
- **Reporter stamping.** Every created ticket records its reporter email, so the read-side filter is meaningful.

**Explicit limitation (deferred).** Because identity is self-asserted, the system cannot stop a user from typing a *colleague's* email. Defeating impersonation requires **ownership verification** (email-OTP, or email+employee-ID checked against the seeded roster, or SSO). This is **deferred** and documented as a known limitation in the README; the seam is designed so a verification step can be inserted before the read path without touching the agent.

**Test:** a prompt-injection attempt to enumerate or access tickets outside the asserted email MUST fail (added to the test suite).

## 10. Non-functional (rubric E 15 / F 10)

- **Config/secrets:** `pydantic-settings` loads from `.env`; startup fails fast if a key is missing. No hard-coded secrets. `.env.example` committed.
- **Robustness:** Jira/LLM API failures → polite message + retry/graceful degrade (fake adapter fallback documented). Edge cases handled.
- **Conversation:** polite/professional/empathetic tone; greetings/small-talk/out-of-scope handled; never hallucinate.
- **Docs:** README (setup, env vars, KB population, run commands, approach); Mermaid architecture diagram; 3–5 min demo video covering all three flows.

## 11. Demoability (per-unit demo gate)

Every unit of work — a milestone or a ticket — ships with a demo, and is not **done** until a human reviewer runs it (or watches it run) and signs off that the demo is good. This is a gate, not a formality: passing tests is necessary but does not close a unit on its own.

**Each unit's demo must have three things:**

1. **A runnable demo.** A concrete, copy-pasteable way to *see the change working against the real system* — a `smartdesk` CLI command, an HTTP call, a UI click-through, or an eval run whose printed numbers are the demo. Prefer the thinnest real path (usually a CLI command) so it runs in seconds. The demo shows behaviour, not internals.
2. **Reviewer sign-off.** The reviewer decides whether the demo is good — judging the actual output, not a description of it. Acceptance is explicit and recorded on the ticket (e.g. a "demo accepted" comment). If the reviewer isn't satisfied, the unit stays open. A step a human must perform (e.g. recording a screen capture) is called out as such, never silently skipped.
3. **The architecture path it exercises.** The demo points at the one canonical Mermaid architecture diagram (README / `docs/architecture.md`) and names **which nodes/edges this demo covers** — so the reviewer sees exactly what part of the system is exercised, and what is *not*. Use a highlighted subset of the canonical diagram (bold the active path, or a per-demo mini-diagram that is a strict subset of it). Keep the canonical diagram **crisp**: one screenful, subsystems named the way the code is.

**Demo flavours by unit type** (pick the thinnest that is honest):
- *Capability* (answer / escalate / status) → a CLI or UI transcript of the whole flow, including the refusal / HITL / isolation guarantees.
- *Retrieval / eval* → the printed metrics table; the numbers **are** the demo (ladder Δ, threshold curve, Ragas scores).
- *Infra / non-functional* (config, robustness) → show the behaviour: the fail-fast message, or a simulated outage degrading politely — not just the code that would do it.

**Collected in `docs/DEMO.md`.** Each unit appends its demo (prereqs → commands → expected output → the diagram path it covers), so the per-unit demos accumulate into the end-to-end walkthrough and the final demo video is just a recording of scripts that already exist.

**Acceptance:** no unit closes without (a) a runnable demo, (b) the reviewer's explicit sign-off that the demo is good, and (c) the slice of the architecture diagram it exercises.

## 12. Milestones (build order)

Ordered so the measuring instrument and baseline precede any improvement work. The **Demo** column is the reviewer-judged demo that closes the milestone (§11); each also names the architecture-diagram path it exercises in `docs/DEMO.md`.

| # | Milestone | Rubric | Demo (reviewer-judged) |
|---|---|---|---|
| M0 | Scaffold: repo, `pyproject`, `config.py` (pydantic-settings), `models.py`, `.env.example` | E/F | `smartdesk check` prints OK, or names every missing key |
| M1 | Knowledge base authored (mixed formats, deliberate gaps) | A | show `kb/` tree + `kb/GAPS.md`; entry count per domain + a doc of each `doc_type` |
| M2 | Indexing pipeline: parse + type-aware chunk router + embed + index | A | `smartdesk ingest` prints the chunk count; inspect a routed chunk per `doc_type` |
| M3 | **Eval harness + gold set** (retrieval eval: Hit@k/MRR) — the instrument | A/bonus | `smartdesk eval retrieval` prints the Hit@k/MRR table |
| M4 | Dense-baseline retrieval + grounded answer w/ citations + refusal; **measure control** | A | `smartdesk ask` → a grounded, cited answer **and** an out-of-KB refusal |
| M5 | Escalation logic + threshold eval (tune T) + HITL confirm | A/B | `smartdesk eval threshold` curve → chosen T; the HITL draft shown before create |
| M6 | Jira ticket creation (write) + fake adapter + post-create feedback | B | `smartdesk escalate …` → draft → confirm → returned ID + link |
| M7 | Ticket status (read) + email map + multi-ticket + none-found + **isolation (no enumeration) + injection test** | C/§9 | `smartdesk status --email …` lists only that reporter; an injection attempt returns nothing |
| M8 | LangGraph orchestration: intent routing + multi-turn + out-of-scope | D | `smartdesk chat` transcript across all three intents with the email remembered |
| M9 | FastAPI backend + Streamlit UI + CLI | D/E | `/health` + `/chat` over HTTP (session threaded); Streamlit click-through of the three flows |
| M10 | Retrieval increments: **+BM25 (measure Δ)**, then **+re-ranker (measure Δ)** | A/bonus | the ladder table (baseline → +BM25 → +rerank) with each Δ and the retention call |
| M11 | Generation eval (Ragas) | bonus | `smartdesk eval generation` prints faithfulness / relevance / context prec+recall |
| M12 | Error handling + README + architecture diagram + demo video | E/F | a simulated Jira/LLM outage degrading politely (no traceback); the rendered diagram; `docs/DEMO.md` run end to end |

## 13. Definition of done (v1)

All three flows work end-to-end (KB answer with citations, ticket creation with HITL + ID, status check by email); dense baseline measured and the improvement ladder reported; T tuned from the threshold sweep; secrets in `.env`; README + the canonical Mermaid architecture diagram committed; **every milestone demoed and signed off by the reviewer (§11), with the per-unit demos collected in `docs/DEMO.md` — each annotated with the slice of the architecture diagram it exercises**; demo video recorded.
