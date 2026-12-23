# `test_ticket_card.py`

**Seam under test:** the ticket card's backend. That is `Conversation.view_ticket` /
`comment_on_ticket`, the `ticket_view` / `ticket_choices` on replies, the Jira adapter
reading category and priority, and `POST /chat/ticket/view` / `/chat/ticket/comment`.
Offline: a scripted classifier, the fake ticketing system, a canned Jira response.

## Why we need these tests

The card shows live ticket data and writes comments to the support platform. These prove it
shows every field, that a comment really reaches the ticket, and that the card can't be used
to read or write someone else's ticket.

| Test | Why it exists / what it catches |
|---|---|
| `test_one_ticket_comes_back_as_a_card_with_category_and_priority` | A single ticket becomes a card; category and priority reach it and the text reply. |
| `test_several_tickets_come_back_as_a_list_and_open_shows_one` | Several tickets become a list; Open (any case) shows one through the scoped read. |
| `test_a_comment_from_the_card_is_posted_and_shown_on_the_card` | The comment is written to the ticket, attributed, shown on the card and traced. |
| `test_someone_elses_ticket_can_be_neither_opened_nor_commented_on` | The §9 boundary holds for the card's actions, with the non-disclosing answer, and nothing is written. |
| `test_without_an_email_the_card_actions_ask_for_it` | No identity, no ticket access. |
| `test_the_jira_adapter_reads_category_and_priority` | The search asks for priority; the IT label and Jira's Highest map to category IT and Critical. |
| `test_the_view_and_comment_endpoints` | HTTP contract: list, open, comment, blank comment refused (422), unknown session (404). |

## How to run

```bash
uv run pytest tests/test_ticket_card.py -v
```
