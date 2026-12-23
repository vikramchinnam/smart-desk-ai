# `agent/` — package

## Responsibility

Turn an Employee's question into a Grounded Answer with Citations, or a refusal that
offers a Support Ticket (Escalation).

## Modules

| File | Role |
|---|---|
| [`answer.py`](answer.md) | the grounding gate (`answer_question`) + `OpenAIAnswerer` |
| [`prompts.py`](prompts.md) | the strict grounded-answering system prompt + context formatting |
| [`escalate.py`](escalate.md) | human-in-the-loop ticket creation (`confirm_and_create`) |
| [`status.py`](status.md) | ticket status read: single-email lookup + rendering (`lookup_tickets`, `render_status`) |
| [`drafter.py`](drafter.md) | ticket drafter: summary, description, category and priority from the conversation (`OpenAITicketDrafter`) |
| [`cache.py`](cache.md) | answer cache: reuse a knowledge-base answer to a repeated question (`AnswerCache`) |

## Walking-skeleton scope

This is the grounding gate from spec §6.3, the T7 escalation write path (spec §7.2), and the
T8 ticket-status read path (spec §7.3, §9). LangGraph orchestration and intent routing
(§7.4) — including interactive multi-ticket selection across turns — are later slices.

## How it's verified

[`tests/test_answer.py`](../../../tests/test_answer.md) (gate logic, offline) and
[`tests/test_ask_flow.py`](../../../tests/test_ask_flow.md) (end-to-end).
