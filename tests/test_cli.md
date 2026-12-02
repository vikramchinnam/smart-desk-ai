# `test_cli.py`

**Seam under test:** `main(argv)` and `render_answer()` in
[`cli.py`](../src/smartdesk/cli.md).

## Why we need these tests

The CLI is the only surface the ticket's acceptance criteria are driven through. These
tests pin its routing and output shape without a subprocess and **without hitting the
network**.

| Test | Why it exists / what it catches |
|---|---|
| `test_no_args_prints_help_and_exits_zero` | Bare `smartdesk` prints help, exits 0. |
| `test_check_exits_zero_when_config_valid` | `check` succeeds when all keys are present. |
| `test_check_reports_missing_key_and_exits_nonzero` | `check` with no config exits non-zero and names the missing key on stderr. |
| `test_render_answer_shows_answer_and_sources` | An answered result renders the prose **and** a Sources list with title/section/doc_id. |
| `test_render_answer_refusal_has_no_sources_section` | A refusal renders just the message — no misleading "Sources:". |
| `test_commands_fail_fast_without_config[ingest/ask]` | `ingest`/`ask` validate config **before** building any OpenAI client — fail fast, and the suite never makes a live call. |

**Note on isolation:** the fail-fast tests `monkeypatch.chdir(tmp_path)` so a real `.env`
in the repo root can't satisfy config and turn the test into an accidental network call.

## How to run

```bash
uv run pytest tests/test_cli.py -v
```
