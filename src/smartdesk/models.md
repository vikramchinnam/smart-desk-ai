# `models.py`

## Responsibility

The Pydantic domain models — the single source of truth for the shapes passed between the
ingestion, retrieval, agent, and ticketing layers. They mirror `GLOSSARY.md`, and they
enforce invariants by **type** rather than by prompt behavior (spec §1).

## Public interface

Enums: `Domain` (IT/HR/Onboarding/Payroll), `DocType` (policy/procedure/table/faq),
`Category` (IT/HR), `Priority`, `TicketStatus`.

Models:

- `ChunkMetadata` — front-matter that rides on every indexed chunk; makes answers citable.
- `Citation` — a reference a Grounded Answer draws on (`doc_id, title, section`).
- `RetrievedChunk` — a chunk returned by the retriever, with `score` and `rank`; the hybrid
  also sets `dense_rank` / `sparse_rank` (its rank under each retriever alone).
- `Employee` — a member of the organisation, identified by a validated email.
- `TicketDraft` — a proposed Support Ticket; `email`, `summary`, `description` mandatory —
  construction fails if any is missing (this *is* the "mandatory fields collected"
  guarantee for the later ticketing slice).
- `Ticket` — a ticket on the platform: `id`, `status`, `summary`, `url`, `comments`, and
  `category` / `priority` when known (shown on the console's ticket card).
- `GoldQuestion` — one entry in the eval gold set.

## Why it's shaped this way

Putting invariants in the type means the rest of the system can trust its inputs: an
invalid `TicketDraft` can't be constructed, a `RetrievedChunk` always carries citable
metadata. T2 uses `ChunkMetadata`, `Citation`, and `RetrievedChunk`; the ticket models are
defined ahead of the slices that use them.

## How it's verified

[`tests/test_models.py`](../../tests/test_models.md) — mandatory-field and email validation
on `TicketDraft`/`Employee`, citable metadata on `RetrievedChunk`, and the enum values.
