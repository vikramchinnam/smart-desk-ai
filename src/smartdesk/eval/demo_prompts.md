# `demo_prompts.py`

## Responsibility

Check that every **Try these** prompt in the console still does what its note promises, so a
live demo never shows a claim the system no longer makes. Run it with
`smartdesk eval demo-prompts` (exit code 1 if anything fails).

## Public interface (the seam)

- `check_routes(groups, classifier) -> list[RouteCheck]`: classify each prompt as the first
  message of a session and compare with its `intent`.
- `check_demo_prompts(groups, retriever, *, k, min_score, margin) -> list[PromptCheck]`:
  search each prompt in every mode it makes a claim about and score the claim.
- `format_routes(routes)` / `format_report(checks)`: aligned tables plus a verdict line.
- `ModeRetriever`: the switchable seam (satisfied by `SwitchableRetriever`).

## Why it's shaped this way

- **Answered means any of the top `k` passages clears the cut-off**, exactly as
  `retrieve_grounded` decides, not just the first one. Hybrid can rank an unrelated document
  first and still answer from a passage further down ("2FA" does this), so a top-1 check
  would make false claims.
- **Thin claims are flagged** (within `DEFAULT_MARGIN`, 0.03, of the cut-off): on stage a small
  wobble in the embeddings could flip them, so prompts are chosen with a clear margin.
- **Routes are checked too.** A prompt the classifier sends to a ticket or out of scope never
  reaches the search, whatever the retrieval says ("my boss rated me unfairly" failed this).
- The answer model's own "not in the context" refusal (the second gate) is not checked.

The prompts themselves and their schema live in
[`ui/demo_prompts.py`](../ui/demo_prompts.py) and `ui/demo_prompts.json`.
