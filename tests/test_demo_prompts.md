# `test_demo_prompts.py`

**Seam under test:** the bundled `ui/demo_prompts.json` (through `load_demo_prompts()`) and
the check in [`eval/demo_prompts.py`](../src/smartdesk/eval/demo_prompts.md). The check runs
over a fake mode-switching retriever and a fake classifier. No network call; the live run is
`smartdesk eval demo-prompts`.

## Why we need these tests

The demo prompts are shown to an audience with a promise attached, so the file must stay
valid and every claim must be checkable, and the check must apply the same gate as the real
answer path or it would approve prompts that misbehave on stage.

| Test | Why it exists / what it catches |
|---|---|
| `test_bundled_prompts_load_with_several_groups` | The shipped file parses against the schema and every group has prompts. |
| `test_every_expected_document_exists_in_the_knowledge_base` | A top-document claim can never name a doc_id the index cannot return. |
| `test_every_prompt_that_switches_mode_makes_a_checkable_claim` | A prompt chosen to show off a mode says what that mode does, so the live check can catch it going stale. |
| `test_prompt_texts_are_unique` | No duplicate buttons in the panel. |
| `test_load_raises_on_a_missing_file` / `test_load_raises_on_an_unknown_search_mode` | A broken file is a clear `DemoPromptsError`, not a crash (the console then shows no panel). |
| `test_a_lower_ranked_passage_above_the_cut_off_counts_as_answered` | Best-of-k, like `retrieve_grounded`: an off-topic #1 does not make an answered prompt look refused. |
| `test_a_refusal_claim_fails_when_any_passage_clears_the_cut_off` | The mirror case: a refusal claim needs every top passage under the cut-off. |
| `test_a_wrong_top_document_fails_even_when_answered` | The ranking claims (dense vs hybrid #1) are checked, not just answer/refuse. |
| `test_a_claim_close_to_the_cut_off_is_flagged_thin` | Claims within 0.03 of the cut-off are marked thin; comfortable ones are not. |
| `test_format_report_marks_failures_thin_claims_and_totals` | The report shows FAIL and thin rows and the totals line. |
| `test_routes_are_checked_as_the_first_message_of_a_session` | Each prompt is classified with no history, and a wrong route fails. |

## How to run

```bash
uv run pytest tests/test_demo_prompts.py -v
```
