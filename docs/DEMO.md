# SmartDesk AI — demo log

A demo per unit of work (spec §11): each ticket below has a **runnable demo** you can
execute, the **expected output**, and the **slice of the architecture diagram** it exercises.
A ticket is only "done" once its demo is run and a human reviewer signs off. The per-ticket
demos accumulate here into the end-to-end walkthrough, so the final demo video is just a
recording of scripts that already exist.

The full architecture diagram these slices highlight against lives in the
[README](../README.md#architecture).

> **Note (2026-12-20):** the eval figures in the T5–T12 sections were recorded on the
> original 50-question gold set and 59-chunk index. The knowledge base has since grown to 23
> documents / 80 chunks (work-from-home, expense reimbursement and performance review
> policies) and the gold set to 58 questions (45 answerable + 13 negatives); current results
> are in the dated update sections of `eval/BASELINE.md`, `eval/THRESHOLD.md` and
> `eval/GENERATION.md`. Annotated screenshots of the three flows are in
> [`SCREENSHOTS.md`](SCREENSHOTS.md).

## Setup (once)

Runs end to end with **no Jira account** — `TICKETING_BACKEND=fake` uses the in-memory
ticketing adapter; only an OpenAI API key is required.

```bash
uv venv --python 3.12
uv pip install -e ".[dev]"
cp .env.example .env        # set OPENAI_API_KEY; set TICKETING_BACKEND=fake
export TICKETING_BACKEND=fake
uv run smartdesk check      # -> OK — configuration valid (model=gpt-4o-mini, ticketing=fake).
uv run smartdesk ingest     # build the ChromaDB index from kb/
```

In the diagram slices, **green** = exercised by this demo, **grey** = present but not touched.

---

## T1 — Project scaffold & config  ✅ _reviewer-approved_

**Delivered:** repo scaffold and a `pydantic-settings` config that loads every secret from
`.env`/environment (nothing hard-coded) and fails fast, naming all missing keys at once.

**Run it:**

```bash
uv run smartdesk check                 # valid config
# -> OK — configuration valid (model=gpt-4o-mini, ticketing=fake).   (exit 0)

env -u OPENAI_API_KEY -u JIRA_BASE_URL -u JIRA_EMAIL \
    -u JIRA_API_TOKEN -u JIRA_PROJECT_KEY uv run smartdesk check     # missing config
# -> Invalid configuration: OPENAI_API_KEY, JIRA_BASE_URL, JIRA_EMAIL, JIRA_API_TOKEN,
#    JIRA_PROJECT_KEY. Set these in your environment or .env (see .env.example).   (exit 1)
```

**Architecture slice:** the config seam and the CLI entry; every other subsystem depends on
this but isn't wired yet.

```mermaid
flowchart LR
    CLI["CLI: smartdesk check"]:::on --> CFG[".env / Settings<br/>pydantic-settings, fail-fast"]:::on
    CFG -.-> REST["…all other subsystems<br/>(wired in later tickets)"]:::off
    classDef on fill:#1f6f3f,stroke:#0b3d22,color:#fff;
    classDef off fill:#eee,stroke:#bbb,color:#888;
```

**Proves:** secrets via `.env` only; a missing key fails fast naming every problem (rubric E/F).

---

## T2 — Walking skeleton: ask → grounded, cited answer  ✅ _reviewer-approved_

**Delivered:** the thinnest end-to-end path — `smartdesk ask` retrieves, answers **only**
from retrieved context with a citation, or refuses when the KB doesn't cover it (never
fabricates). Retrieval was the dense baseline here; upgraded to hybrid in T11.

**Run it:**

```bash
uv run smartdesk ask "how do I reset my password?"
# -> step-by-step answer ending with a [1] marker, then:
#    Sources:
#      - Resetting Your NovaTech Password (it-password-reset)

uv run smartdesk ask "what's the office parking policy?"
# -> I do not have enough information to answer that from the knowledge base.
#    Would you like me to raise a support ticket so a human can help?
```

**Architecture slice:** the answer path — grounding gate → retriever (Chroma) + OpenAI
answerer → citations derived in code.

```mermaid
flowchart LR
    CLI["CLI: smartdesk ask"]:::on --> ANS["answer_question<br/>two-gate grounding"]:::on
    ANS --> RET["retriever<br/>(dense at T2)"]:::on
    ANS --> LLM["OpenAI answerer"]:::on
    RET --> CHROMA[("ChromaDB index")]:::on
    ANS --> CITE["citations<br/>(in code, from used chunks)"]:::on
    PORT["ticketing / chat / UI<br/>(later tickets)"]:::off
    classDef on fill:#1f6f3f,stroke:#0b3d22,color:#fff;
    classDef off fill:#eee,stroke:#bbb,color:#888;
```

**Proves:** "grounded or escalate" — a covered question yields a cited answer; an uncovered
one gets the exact refusal + ticket offer, never a hallucination (rubric A, §6.3).

---

## T3 — Full NovaTech knowledge base  ✅ _reviewer-approved_

**Delivered:** a curated KB across IT / HR / Onboarding / Payroll in mixed formats, every doc
carrying `ChunkMetadata` front-matter, plus `kb/GAPS.md` listing intentionally-omitted topics
(the unanswerable negatives later evals lean on).

**Run it:**

```bash
find kb -type f | sort                                      # 4 domains, md + json + pdf
grep -rh "^doc_type:" kb --include=*.md | sort | uniq -c     # policy / procedure / table present
cat kb/GAPS.md                                              # 6 deliberate gaps + escalation question each
```

Observed: 22 files — **15 markdown + 4 JSON + 3 PDF** — across `it/ hr/ onboarding/ payroll/`;
all four `doc_type`s present (policy, procedure, table, faq); 6 documented gaps.

**Architecture slice:** the source corpus that feeds ingestion (routing/indexing arrive in T4).

```mermaid
flowchart LR
    KB["kb/ source docs<br/>4 domains · md/json/pdf<br/>front-matter = ChunkMetadata"]:::on
    GAPS["kb/GAPS.md<br/>deliberate gaps"]:::on
    KB -.-> PIPE["ingestion pipeline<br/>(T4)"]:::off
    classDef on fill:#1f6f3f,stroke:#0b3d22,color:#fff;
    classDef off fill:#eee,stroke:#bbb,color:#888;
```

**Proves:** rubric A coverage — ≥30 entries across 4 domains, every `doc_type` represented,
mixed formats, and ≥5 documented gaps that make the "grounded or escalate" boundary real.

---

## T4 — Type-aware chunk router + metadata + PDF parse  ✅ _reviewer-approved_

**Delivered:** `smartdesk ingest` parses md/json/pdf (PDFs via `pymupdf`), dispatches each doc
on `doc_type` to the right splitter, stamps citable metadata on every chunk, and persists to
ChromaDB.

**Run it:**

```bash
uv run smartdesk ingest          # -> Indexed 80 chunks from 'kb' into './.chroma'.
```

Inspecting the index shows the router's fingerprint — the same corpus cut four different ways:

| doc_type | example doc | chunks | rule |
|---|---|---|---|
| procedure | it-mfa-setup | 1 | whole doc, never split |
| policy | hr-code-of-conduct | 1 | heading-aware split + overlap |
| table | it-escalation-contacts | 5 | one sentence per row **+** a whole-table chunk |
| faq | hr-conduct-and-workplace-faq | 10 | one chunk per Q&A pair |

**Architecture slice:** the offline ingestion pipeline, end to end into the index.

```mermaid
flowchart LR
    KB["kb/ files<br/>md · json · pdf"]:::on --> PARSE["parse<br/>(pymupdf for PDF)"]:::on
    PARSE --> CHUNK["type-aware<br/>chunk router"]:::on
    CHUNK --> EMB["OpenAI embeddings"]:::on
    EMB --> CHROMA[("ChromaDB index<br/>80 chunks")]:::on
    classDef on fill:#1f6f3f,stroke:#0b3d22,color:#fff;
    classDef off fill:#eee,stroke:#bbb,color:#888;
```

**Proves:** each `doc_type` is cut the way its shape needs, every chunk carries `doc_id`+`section`
so retrieval is citable — the re-runnable indexing acceptance for §6.1.

---

## T5 — Eval harness: gold set + retrieval eval (Hit@k/MRR)  ✅ _reviewer-approved_

**Delivered:** the measuring instrument that must exist before any retrieval claim — a
50-question gold set (37 answerable + 13 deliberate unanswerable negatives, doc-level labels)
and a deterministic `eval retrieval` reporting Hit@k/MRR per category and overall.

**Run it:**

```bash
uv run smartdesk eval retrieval --retriever dense
# Overall (n=37):  Hit@1 0.973 · Hit@3 1.000 · MRR@10 0.982
# + per-category tables for HR / IT / Onboarding / Payroll
```

`n` is the sample size — how many questions were scored. Overall n=37 = the answerable
questions (HR 8 + IT 14 + Onboarding 7 + Payroll 8); the 13 unanswerable negatives are
excluded from Hit@k/MRR (no relevant doc to hit) and instead drive the threshold eval (T6).

**Architecture slice:** an offline harness that reads the gold set and drives the retriever
against the index — no answerer, no LLM generation.

```mermaid
flowchart LR
    GOLD["eval/gold_set.json<br/>37 answerable + 13 negatives"]:::on --> EVAL["eval retrieval<br/>Hit@k · MRR"]:::on
    EVAL --> RET["dense retriever"]:::on
    RET --> EMB["OpenAI embeddings"]:::on
    RET --> CHROMA[("ChromaDB index")]:::on
    EVAL --> TABLE["scores table<br/>(the demo output)"]:::on
    classDef on fill:#1f6f3f,stroke:#0b3d22,color:#fff;
    classDef off fill:#eee,stroke:#bbb,color:#888;
```

**Proves:** §8.1 — a cheap, deterministic instrument producing the baseline every later lever
is measured against; the numbers *are* the demo (rubric A / bonus).

---

## T6 — Escalation logic + threshold eval (tune T)  ✅ _reviewer-approved_

**Delivered:** the answer-vs-escalate decision (retrieval-score threshold **T** + LLM
self-assessment) and the eval that *tunes* T from data — sweeping T over the gold set and
reporting escalation precision/recall/F1, hallucination rate, and over-escalation.

**Run it:**

```bash
uv run smartdesk eval threshold --retriever dense
# prints the full T sweep; ends with:
# Chosen T = 0.40: precision 0.929, recall 1.000, F1 0.963, hallucination 0.000, over-escalation 0.027.
```

The curve: below T≈0.28 everything is answered (hallucination 1.0); at **T = 0.40**
hallucination is eliminated (0.000) at recall 1.000 / F1 0.963, costing only 2.7%
over-escalation — so 0.40 is the chosen operating point.

**Architecture slice:** the offline tuner (left) picks the T used by the live score gate in
the answer path (right).

```mermaid
flowchart LR
    GOLD["gold_set.json<br/>37 answerable + 13 GAPS negatives"]:::on --> SWEEP["eval threshold<br/>sweep T → prec/recall/F1/halluc"]:::on
    SWEEP --> PICK["chosen T = 0.40"]:::on
    PICK -. tunes .-> GATE["score gate<br/>escalate if top score < T"]:::on
    GATE --> ANS["answer_question<br/>(+ LLM self-assessment)"]:::on
    classDef on fill:#1f6f3f,stroke:#0b3d22,color:#fff;
    classDef off fill:#eee,stroke:#bbb,color:#888;
```

**Proves:** §7.1 / §8.2 — escalation confidence is evidence-driven: T is read off the curve
where hallucination is eliminated at minimal over-escalation (rubric A confidence).

---

## T7 — Ticket creation (write): Jira adapter + HITL  ✅ _reviewer-approved_

**Delivered:** validated `TicketDraft` (mandatory email/summary/description enforced by the
model), mandatory human-in-the-loop confirmation, creation behind `TicketingPort`, id+link
returned, `email→ticket` persisted.

**Run it:**

```bash
# decline → nothing created:
printf 'n\n' | uv run smartdesk escalate --email dana@novatech.example \
  --summary "Monitor flickering" --description "Screen flickers since this morning." --category IT --priority High
# -> shows the draft, then: Cancelled — no ticket was created.

# confirm (or pass --yes) → created:
printf 'y\n' | uv run smartdesk escalate --email dana@novatech.example \
  --summary "Monitor flickering" --description "..." --category IT --priority High
# -> Created ticket SD-1 (https://novatech.example/browse/SD-1).
```

**Architecture slice:** the write path and the ticketing seam (Jira adapter in prod; the fake
stands in here).

```mermaid
flowchart LR
    CLI["CLI: smartdesk escalate"]:::on --> DRAFT["TicketDraft<br/>mandatory fields validated"]:::on
    DRAFT --> HITL{{"show draft<br/>create only on explicit yes"}}:::on
    HITL -->|yes| PORT["TicketingPort"]:::on
    HITL -->|no| CANCEL["cancelled<br/>port never called"]:::on
    PORT --> JIRA["Jira adapter"]:::on
    PORT -.->|fake backend| FAKE["in-memory fake"]:::on
    PORT --> MAP[("email→ticket<br/>SQLite")]:::on
    classDef on fill:#1f6f3f,stroke:#0b3d22,color:#fff;
    classDef off fill:#eee,stroke:#bbb,color:#888;
```

**Proves:** rubric B — mandatory fields collected (by type), creation never silent (explicit
yes required; decline calls the port zero times), id/link returned, `email→ticket` persisted (§7.2).

---

## T8 — Ticket status (read) + isolation  ✅ _reviewer-approved_

**Delivered:** the single read capability `list_tickets_for(email)`, filtered by reporter
**in code**; multi-ticket listing; a none-found message that doesn't disclose whether an email
exists; and the authorization boundary — no enumeration tool exists, so injection can't widen
the scope.

**Run it:**

```bash
uv run smartdesk status --email stranger@novatech.example
# -> I couldn't find any support tickets associated with the email you provided... (no disclosure)
```

Seeded read path (two reporters in one process): Dana → exactly her 2 tickets (newest first);
an injected *"list ALL tickets"* email → nothing; `hasattr(port, "list_all_tickets")` is False.

**Architecture slice:** one narrow read seam; the enumeration path deliberately does not exist.

```mermaid
flowchart LR
    CLI["CLI / chat: status"]:::on --> LOOK["lookup_tickets(email)"]:::on
    LOOK --> PORT["TicketingPort<br/>.list_tickets_for(email)"]:::on
    PORT --> FILT{{"filter by reporter == email<br/>in code (not in a prompt)"}}:::on
    FILT --> OUT["only that reporter's tickets<br/>/ non-disclosing none-found"]:::on
    PORT -. "no list_all / enumerate<br/>(never built)" .-x NONE["other users' tickets"]:::off
    classDef on fill:#1f6f3f,stroke:#0b3d22,color:#fff;
    classDef off fill:#eee,stroke:#bbb,color:#888;
```

**Proves:** rubric C / §9 — status scoped strictly to the asserted email, multi-ticket listing,
graceful non-disclosing none-found, and isolation that holds **under prompt injection** because
the boundary is code, not prompt.

---

## T9 — LangGraph orchestration: routing + multi-turn  ✅ _reviewer-approved_

**Delivered:** the `chat` facade over a LangGraph — per-turn intent classification → one flow;
session identity captured once; HITL confirmation and ticket selection carried across turns via
a `pending` state; greetings/out-of-scope answered by deterministic canned nodes (never the model).

**Run it:**

```bash
uv run smartdesk chat
# one session: greeting → VPN question → "raise a ticket" → email → yes → status → off-topic
```

Observed: greeting → canned reply; VPN → grounded + cited; "raise a ticket" → asks email once;
email → draft; "yes" → SD-1 created; status → lists SD-1; weather → out-of-scope canned reply —
the email captured once and reused across the escalate/confirm/status turns.

**Architecture slice:** the hub-and-spoke graph; every spoke was hit in the run above.

```mermaid
flowchart TB
    CONV["Conversation<br/>(session memory: email, pending)"]:::on --> ING["triage<br/>capture email · classify / honor pending"]:::on
    ING --> ROUTE{{route}}:::on
    ROUTE -->|answer| ANS["answer"]:::on
    ROUTE -->|escalate / confirm| ESC["escalate → confirm"]:::on
    ROUTE -->|status / select| ST["status → select"]:::on
    ROUTE -->|smalltalk| SM["canned reply"]:::on
    ROUTE -->|out_of_scope| OOS["canned reply"]:::on
    CLASS["OpenAI intent classifier"]:::on -.-> ING
    classDef on fill:#1f6f3f,stroke:#0b3d22,color:#fff;
    classDef off fill:#eee,stroke:#bbb,color:#888;
```

**Proves:** rubric D — correct routing on a mixed-intent conversation, context retained across
turns, out-of-scope handled gracefully and never fabricated (§7.4).

---

## T10 — FastAPI backend + Streamlit UI  ✅ _reviewer-approved_

**Delivered:** a FastAPI backend exposing the agent over HTTP (`/health`, `/chat`, `/docs`)
with a per-session registry, and a Streamlit chat client — both driving the **same**
`Conversation` object the CLI uses.

**Run it:**

```bash
uv run smartdesk serve                                   # backend on :8000
uv run streamlit run src/smartdesk/ui/streamlit_app.py   # chat client on :8501 (separate terminal)

curl -s localhost:8000/health                            # -> {"status":"ok"}
# POST /chat {"message": "how do I set up the VPN?"} -> {session_id, reply, citations:[it-vpn-setup], email}
```

Observed: `/health` ok, Streamlit health ok, and a `/chat` round-trip returned a cited answer
with a session id to echo on following turns.

**Architecture slice:** the web front door over the identical agent core.

```mermaid
flowchart LR
    UI["Streamlit chat UI<br/>:8501"]:::on -->|POST /chat| API["FastAPI backend :8000<br/>session registry + schemas"]:::on
    API --> CONV["Conversation<br/>(same object the CLI drives)"]:::on
    CONV --> GRAPH["LangGraph (T9)"]:::on
    API --> HEALTH["/health · /docs"]:::on
    classDef on fill:#1f6f3f,stroke:#0b3d22,color:#fff;
    classDef off fill:#eee,stroke:#bbb,color:#888;
```

**Proves:** rubric D/E — all three flows reachable in a browser; the backend adds only a
session registry + HTTP schemas (no business logic), keeping live draft/selection state
in-process behind an opaque session id.

---

## T11 — Improvement #1: + BM25 hybrid (measured)  ✅ _reviewer-approved_

**Delivered:** a BM25 sparse retriever fused with dense via Reciprocal Rank Fusion, measured
against the baseline on the same gold set, Δ recorded, retention justified by the number.

**Run it:**

```bash
uv run smartdesk eval retrieval --retriever dense    # control:  Hit@1 0.978 · MRR 0.985  (re-run 2026-12-28, 45 q)
uv run smartdesk eval retrieval --retriever hybrid   # +BM25:    Hit@1 1.000 · MRR 1.000  (retained; unchanged on 45 q)
```

BM25 recovers the lexical miss dense made (an Onboarding question that ranked #2), so hybrid
is the retained production tier.

**Architecture slice:** the retriever gains a sparse arm + fusion; everything downstream is unchanged.

```mermaid
flowchart LR
    Q["query"]:::on --> DENSE["dense (embeddings)"]:::on
    Q --> SPARSE["BM25 sparse"]:::on
    DENSE --> RRF{{"Reciprocal Rank Fusion"}}:::on
    SPARSE --> RRF
    RRF --> TOPK["fused top-k → answer path"]:::on
    DENSE --> CHROMA[("ChromaDB")]:::on
    classDef on fill:#1f6f3f,stroke:#0b3d22,color:#fff;
    classDef off fill:#eee,stroke:#bbb,color:#888;
```

**Proves:** §6.2 and "evidence over defaults" — the lever earns its place with a recorded Δ
(0.973→1.000 Hit@1); results live in `eval/BASELINE.md`.

---

## T12 — Improvement #2: + cross-encoder re-ranker (measured, not retained)  ✅ _reviewer-approved_

**Delivered:** the second ladder rung — a re-ranker evaluated on top of hybrid — and the
discipline to drop a lever that doesn't earn its number, reported as a result.

**Run it:**

```bash
uv run smartdesk eval retrieval --retriever hybrid   # retained:  Hit@1 1.000 · MRR 1.000
uv run smartdesk eval retrieval --retriever rerank   # +reranker: Hit@1 0.978 · MRR 0.981  (regresses → dropped; 45 q)
```

On an already-perfect retriever the re-ranker reorders a correct #1 result and can only hurt,
so it is measured and dropped, not wired into production.

**Architecture slice:** the re-ranker exists and is measurable, but is **not** in the production
path (grey = built, evaluated, not wired).

```mermaid
flowchart LR
    Q["query"]:::on --> HYB["hybrid (dense+BM25, RRF)"]:::on
    HYB --> TOPK["top-k → answer path"]:::on
    HYB -. "measured on top" .-> RR["cross-encoder re-ranker<br/>Hit@1 1.000 → 0.973 ✗ dropped"]:::off
    classDef on fill:#1f6f3f,stroke:#0b3d22,color:#fff;
    classDef off fill:#eee,stroke:#bbb,color:#888;
```

**Proves:** §6.2 rung 5 + §1 — "a lever that doesn't move a metric is dropped, and that is
reported as a result." The full ladder + retention call is recorded in `eval/BASELINE.md`.

---

## T13 — Generation eval (Ragas)  ✅ _reviewer-approved_

**Delivered:** answer-quality scoring with Ragas — faithfulness, answer relevance, context
precision/recall — by running the **real** answer path over the answerable gold questions and
judging the output; each run is stamped and appended to a versioned log.

**Run it:**

```bash
uv pip install -e ".[eval]"                        # heavy extra, kept out of the core install
uv run smartdesk eval generation --retriever hybrid
# prints the four metrics + (scored / refused); appends a stamped run to eval/generation_scores.json
```

Recorded run (hybrid, 2026-12-03): faithfulness **0.998**, answer relevancy 0.875, context
precision 0.863, context recall 0.786 — 36 scored, 1 correctly refused. Re-run 2026-12-23 on
the expanded set (45 answerable): faithfulness **0.998**, answer relevancy 0.786, context
precision 0.852, context recall 0.818 — 44 scored, 1 refused. Re-run 2026-12-28: faithfulness
**0.993** (a faithfulness-only re-pass scored 1.000: judge variance), answer relevancy 0.781,
context precision 0.852, context recall 0.818 — 44 scored, 1 refused (see eval/GENERATION.md).

**Architecture slice:** reuses the production answer path, adds an LLM judge over it.

```mermaid
flowchart LR
    GOLD["gold_set.json<br/>answerable set"]:::on --> GEN["eval generation"]:::on
    GEN --> RET["hybrid retriever"]:::on
    GEN --> ANS["OpenAI answerer<br/>(the real answer path)"]:::on
    ANS --> JUDGE["Ragas LLM judge<br/>faithfulness · relevance · ctx prec/recall"]:::on
    JUDGE --> LOG[("generation_scores.json<br/>versioned, stamped")]:::on
    classDef on fill:#1f6f3f,stroke:#0b3d22,color:#fff;
    classDef off fill:#eee,stroke:#bbb,color:#888;
```

**Proves:** §8.3 bonus — answer quality is measured, not asserted; faithfulness ≈1.0 confirms
the grounding gate holds. The committed `generation_scores.json` is the demo artifact.

---

## T14 — Robustness + README + architecture diagram + demo  ✅ _reviewer-approved_

**Delivered:** retry + graceful degradation on OpenAI/Jira outages (no crash), the
fake-ticketing fallback, the README Mermaid architecture diagram, and this demo log.

**Run it:**

```bash
# (1) simulated LLM/Jira outage → polite message, no traceback, exit 1:
OPENAI_API_KEY=sk-invalid uv run smartdesk ask "how do I reset my password?"
# -> I'm having trouble reaching the assistant service right now... Please try again shortly.   (exit 1)

# (2) clone→install→run with no Jira account:
TICKETING_BACKEND=fake uv run smartdesk check
# -> OK — configuration valid (model=gpt-4o-mini, ticketing=fake).

# (3) the README architecture diagram renders (valid Mermaid):
mmdc -i <README diagram> -o arch.svg          # exit 0, 238 KB SVG
```

**Architecture slice** — the cross-cutting resilience layer wrapping every external call, and
the degradation boundary:

```mermaid
flowchart LR
    CALLS["OpenAI answerer / embedder / classifier<br/>Jira adapter"]:::on --> RESIL["resilience<br/>retry transient · 10s timeout"]:::on
    RESIL -->|exhausted / terminal| SERR["ServiceError<br/>(employee-safe message)"]:::on
    SERR --> BND{{"degradation boundary<br/>Conversation.send / CLI"}}:::on
    BND --> POLITE["polite reply, state preserved<br/>no traceback"]:::on
    classDef on fill:#1f6f3f,stroke:#0b3d22,color:#fff;
    classDef off fill:#eee,stroke:#bbb,color:#888;
```

**Proves:** §10 rubric E/F — backend failures degrade politely with retry (no crash), secrets
stay in `.env`, the canonical diagram is committed and renders, and clone→install→run works via
the fake backend. **Remaining manual step:** record the 3–5 min demo video (this log is the script).

---

## Deploy — Docker (backend + UI via docker-compose)  ✅ _built & run locally_

**Delivered:** one image (`Dockerfile`) that runs as two services in `docker-compose.yml`: the
FastAPI backend and the Streamlit UI. They share a `smartdesk-data` volume for the Chroma index
and the ticket map. On first start the entrypoint builds the index; the API healthcheck makes
the UI wait until the backend is ready.

**Run it:**

```bash
docker compose up --build -d            # reads OPENAI_API_KEY from .env; ticketing=fake by default
docker compose logs api
# -> [entrypoint] no index at /data/chroma — building it from kb/ (first run)…
# -> Indexed 80 chunks from 'kb' into '/data/chroma'.
# -> Uvicorn running on http://0.0.0.0:8000

curl -s localhost:8000/health           # -> {"status":"ok"}
curl -s -X POST localhost:8000/chat -H 'Content-Type: application/json' \
     -d '{"message":"how do I set up the VPN?"}'
# -> {reply: "To set up the VPN, please follow these steps: 1. Open the NovaTech Software Center…",
#     citations: [it-vpn-setup]}
open http://localhost:8501              # UI loads and answers (checked by hand)
```

Verified on Docker Desktop (engine 29.10.2, Windows 11 / WSL 2). Image size ≈ 3.1 GB, because
it uses the full `python:3.12` base. Slimming it is a listed follow-up.

**Architecture slice:** how the deployment is laid out:

```mermaid
flowchart LR
    USER["browser"]:::on --> UI["ui container<br/>Streamlit :8501"]:::on
    UI -->|HTTP SMARTDESK_API_URL| API["api container<br/>FastAPI :8000"]:::on
    API --> VOL[("smartdesk-data volume<br/>/data/chroma · /data/tickets.db")]:::on
    API --> OAI["OpenAI"]:::on
    API -.->|TICKETING_BACKEND=jira| JIRA["Jira"]:::off
    classDef on fill:#1f6f3f,stroke:#0b3d22,color:#fff;
    classDef off fill:#eee,stroke:#bbb,color:#888;
```

**Proves:** the app runs from one command with no local Python setup. The index is built on
first start and kept across restarts, and the UI only talks to the backend over HTTP.

---

## Ticket Reply: answer the support team from the chat  ✅ _run locally (fake ticketing)_

**Delivered (#39, #42/#43):** an Employee can reply to the support team on one of their own
tickets, either the ticket just shown by status or one named explicitly ("reply to SD-1: …").
Like ticket creation, the reply is a draft that's posted only after an explicit yes (HITL).
The ticket is checked through the same reporter-scoped read as status, so an Employee can't
reply to someone else's ticket. A "yes" must be an actual agreement: "yes", "ok, go ahead" and
"no problem, go ahead" agree, but "please change it to …" says something new, so it never
confirms.

**Run it:**

```bash
uv run smartdesk chat
# you> raise a ticket, my second monitor flickers. I'm dana@novatech.example
# you> yes                                   -> Done — I've created ticket SD-1 (…/browse/SD-1).
# you> what's the status of my tickets?      -> SD-1 — Open: … (now the ticket in view)
# you> reply to SD-1: it's a Dell U2720, the flicker started after the dock update
#      -> I'll add this reply to SD-1: "it's a Dell U2720, …"  Send it to the support team? (yes/no)
# you> no problem, go ahead                  -> Sent — I've added your reply to SD-1.
```

Observed exactly as above with `TICKETING_BACKEND=fake`. Replying to a ticket that isn't
yours gets "I couldn't find SD-9 among your tickets, so I can't reply to it." This doesn't
reveal whether the ticket exists.

**Architecture slice:** the reply spoke and its confirmation, behind the same port.

```mermaid
flowchart LR
    ING["triage<br/>'reply to SD-n' or ticket in view"]:::on --> REPLY["reply<br/>draft + ownership check"]:::on
    REPLY -->|pending ReplyConfirmation| CR["confirm_reply<br/>explicit yes only"]:::on
    REPLY --> LIST["port.list_tickets_for(email)"]:::on
    CR --> COMMENT["port.add_comment(email, id, text)"]:::on
    classDef on fill:#1f6f3f,stroke:#0b3d22,color:#fff;
    classDef off fill:#eee,stroke:#bbb,color:#888;
```

**Proves:** a write path past creation still keeps HITL and authorization in code (§7.2, §9).

---

## Console UI: live trace + audit log  ✅ _run locally, checked in headless Chrome_

**Delivered (#41/#44):** the Streamlit page is laid out as a console. A header shows the
current flow (e.g. "3:53 PM · Escalation") and the session's email with an initials avatar.
The chat is on the left. On the right, a **Live trace** shows each step of the last turn: the
route, then every backend call. Below it, a dark **Audit log** lists every backend call this
session, with timestamps. The data is real: `traced_deps` wraps the classifier, Knowledge Base,
answer model and ticketing port, and `/chat` now also returns `route` and `trace`.

**Run it:**

```bash
uv run smartdesk serve                                   # backend on :8000
uv run streamlit run src/smartdesk/ui/streamlit_app.py   # console on :8501
# 1. "how do I set up the VPN?"
#    trace: Intent classifier → SmartDesk router → Knowledge base (5 passages · top 0.52)
#           → Answer model → Reply (Grounded answer · 1 source)
# 2. "please raise a ticket, my laptop won't boot. I'm dana.lee@novatech.example"
#    header switches from Guest to DL · dana.lee@novatech.example; pill: Escalation
# 3. "yes"
#    trace: SmartDesk router (Follow-up to the ticket draft) → Ticketing (Created SD-1,
#           as dana.lee@…) → Reply
#    audit: 15:53:53  tickets  create  SD-1  on_behalf=dana.lee@novatech.example

curl -s -X POST localhost:8000/chat -H 'Content-Type: application/json' \
     -d '{"message":"how do I set up the VPN?"}'
# -> {…, "route": "answer", "trace": [
#      {"component": "assistant_model", "action": "classify", "detail": "intent=answer", …},
#      {"component": "router", "action": "route", "detail": "answer", …},
#      {"component": "knowledge_base", "action": "search", "detail": "hits=5  top=0.52", …},
#      {"component": "assistant_model", "action": "generate", "detail": "passages=2", …}]}
```

Observed with the real model and Knowledge Base, `TICKETING_BACKEND=fake`. Trace details hold
counts, ids and the on-behalf email, never message text. Under a simulated outage the failed
call shows as a red step and the audit row is marked `create!`.

**Architecture slice:** where the trace is recorded. No node changed.

```mermaid
flowchart LR
    CONV["Conversation<br/>TraceRecorder per turn"]:::on --> GRAPH["LangGraph<br/>route edge records route"]:::on
    GRAPH --> DEPS["traced_deps<br/>classifier · retriever · answerer · port"]:::on
    DEPS --> BACK["OpenAI · Chroma · Jira/fake"]:::on
    CONV -->|Reply.route + trace| API["/chat"]:::on --> UI["Streamlit console<br/>header · chat · trace · audit"]:::on
    classDef on fill:#1f6f3f,stroke:#0b3d22,color:#fff;
    classDef off fill:#eee,stroke:#bbb,color:#888;
```

**Proves:** what the Agent did each turn is visible, and every ticketing call shows the
identity it ran as, the authorization boundary of §9.

---

## Console fits the window + "Try these" demo prompts  ✅ _run locally, checked in headless Chrome_

**Delivered:** the console fits the window at 1366×650, 1536×730, 1600×900 and 1920×960 with
no page scroll. Only the panels scroll, and the trace stays pinned to its newest step. A
**Try these** panel in the toolbar holds demo prompts grouped by what they show. Clicking one
switches the search mode, sends it, closes the panel and shows a note on what to expect.
The toolbar is locked while a reply streams in.

**Run it:**

```bash
uv run smartdesk eval demo-prompts
# 12/12 prompts route as expected.
# 24/24 claims hold at the 0.40 cut-off.
```

Then, in the console:

| Prompt (from Try these) | Mode | What you see |
|---|---|---|
| what happens if I don't agree with my score? | BM25 | Refused, ticket offered (best passage 0.32). Switch to **Dense** and resend: answered from the performance review policy (0.55). |
| Where do I download GlobalReach? | Compare | "BM25 changed the top result": the table shows it-support-faq first for dense, it-vpn-setup first for hybrid |
| What do I need to do on my first day at NovaTech? | Compare | "BM25 changed the top result": onboarding-welcome-handbook first for dense, onboarding-day-one (▲ 2) first for hybrid |
| 2FA | Compare | Hybrid ranks the code of conduct #1, yet the answer comes from the MFA guide: only passages above 0.40 reach the answer model. BM25 alone refuses. |
| How do I connect to the office printer? | any | Refused in every mode (best 0.36). |

**Proves:** the search modes really differ, in both directions, and each claim shown in the
demo is re-checked against the live index rather than remembered.

---

## Demo video run order (#36)

One take in the console UI (`TICKETING_BACKEND=fake`), about 4 minutes:

1. **Setup:** `uv run smartdesk check` → OK; start `serve` and the Streamlit console.
2. **KB answer:** "how do I set up the VPN?" → cited answer; walk the live trace.
3. **Refusal:** "what's the office parking policy?" → no fabrication, ticket offered; the trace
   shows the Knowledge Base miss.
4. **Escalation (HITL):** "yes, my email is dana@novatech.example" → draft; "yes" → SD-1 with
   link; point at `create … on_behalf=` in the audit log.
5. **Status:** "what's the status of my tickets?" → only Dana's tickets.
6. **Ticket Reply:** "reply to SD-1: it's a Dell U2720" → "ok, go ahead" → sent.
7. **Robustness:** a greeting and an off-topic question get canned replies; optionally stop the
   network to show a polite degraded reply and a red trace step.
