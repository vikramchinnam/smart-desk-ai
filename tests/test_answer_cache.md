# `test_answer_cache.py`

**Seam under test:** [`AnswerCache`](../src/smartdesk/agent/cache.md) and the answer node's
use of it through the real graph (`Conversation`). The cache runs on a fake clock; the
retriever and answer model are counting fakes. No network call.

## Why we need these tests

A cache that hits too eagerly serves the wrong answer, or one person's details to another;
one that never hits only costs memory. These pin both sides, and prove a hit really skips
the backend calls rather than just claiming to in the trace.

| Test | Why it exists / what it catches |
|---|---|
| `test_normalize_ignores_case_spacing_quotes_and_end_punctuation` | Trivial differences in how a question is typed still match. |
| `test_the_same_question_in_other_words_of_case_and_spacing_hits` | A stored answer comes back with when it was stored. |
| `test_answers_are_kept_apart_by_search_mode` | Dense and BM25 can retrieve different passages, so their answers never mix. |
| `test_messages_with_an_email_or_nothing_to_match_are_never_cached` | The sharing guard, plus empty messages. |
| `test_compare_shares_hybrids_answers_but_always_searches` | Compare and Hybrid share one entry; only Compare must search on a hit. |
| `test_an_entry_expires_after_its_time_to_live` | Expiry at exactly the TTL, and the expired entry is dropped. |
| `test_the_least_recently_used_entry_is_evicted_first` | A recent hit protects an entry from eviction. |
| `test_invalid_limits_are_refused` | A zero TTL or size is a configuration error here (wiring turns TTL 0 into no cache). |
| `test_concurrent_writers_never_exceed_the_size_limit` | Worker threads from `/chat/stream` share the cache safely. |
| `test_a_repeated_question_skips_the_search_and_the_model_and_says_so` | Call counts prove the skip; the trace shows `store`, then `hit` with no search or generate. |
| `test_sessions_sharing_a_cache_reuse_each_others_answers` | The API's shared cache works across sessions. |
| `test_a_cached_refusal_still_offers_a_ticket` | A reused refusal leaves the ticket offer live, so "yes" goes on to escalate. |
| `test_switching_to_another_ranking_searches_afresh` | The mode the turn runs in is part of the key. |
| `test_compare_reuses_a_cached_answer_but_still_runs_its_search` | Call counts: Compare searches every time (its table) but the model runs once. |
| `test_an_answer_first_written_in_compare_is_reused_by_hybrid` | The sharing works in both directions. |
| `test_a_message_with_an_email_says_why_the_cache_was_not_used` | The email guard is visible in the trace too. |
| `test_without_a_cache_every_question_is_answered_afresh` | Caching off (TTL 0) behaves exactly as before, with no cache steps. |

## How to run

```bash
uv run pytest tests/test_answer_cache.py -v
```
