# Stabilization status

Reference HEAD: `99de8c6` (`0.5.0`). The working tree implements the roles and
skills lots. The package version stays `0.5.0` until a release is authorized.
No paid API was called during the local checks.

## FIX-01 to FIX-10

| ID | Status | Evidence |
|---|---|---|
| FIX-01 | Corrected | `helpers.prompt` uses `prompt_first` / `prompt_compare`. Allowlists are applied before any call. Tests: `test_compare_mode_honors_allowlist`, `test_empty_env_allowlist_calls_nobody`, `test_prompt_view_passes_settings_allowlist`, `test_summarizer_respects_allowed_providers`. |
| FIX-02 | Corrected | `Agent.run` resolves `RunRequest.intent` and related options in one place. Tests: `test_direct_agent_run_honors_request_intent_without_planner`, `test_direct_agent_run_rejects_conflicting_forced_intent`, `test_direct_agent_run_uses_messages_when_conversation_is_absent`. |
| FIX-03 | Corrected | Budget is checked before the first call; chat completions forward `max_output_tokens`. Tests: `test_first_call_that_exceeds_token_budget_is_not_completed`, `test_budget_is_checked_before_the_first_call`, `test_chat_completion_forwards_max_output_tokens`, `test_invalid_json_still_records_usage`. |
| FIX-04 | Corrected | Conversation turns reserve the run, then finalize under a short transaction. Stale workers cannot unlock a newer run. Tests: `test_idempotent_replay_returns_original_without_second_call`, `test_stale_worker_does_not_unlock_a_newer_run`, `test_turn_status_preserves_max_steps`. |
| FIX-05 | Corrected | `save_summary` locks the conversation and rejects stale coverage. Hide/delete invalidates summaries under the same lock. Tests: `test_save_summary_locks_and_rejects_stale_coverage`, `test_hide_message_invalidates_summary_under_lock`. |
| FIX-06 | Corrected | Traces record the model actually used. Test: `test_trace_records_the_model_actually_used`. |
| FIX-07 | Corrected | Compaction follows the threshold unless forced. Incompatible JSON backends are refused. Tests: `test_compact_respects_threshold_unless_forced`, `test_summarizer_refuses_incompatible_json_backend`, `test_llama_does_not_advertise_generic_structured_json`. |
| FIX-08 | Corrected with a remaining tool limit | Empty arguments are validated. Timeouts return without waiting for the worker. Non-idempotent retries stay forbidden. Tests: `test_tool_validates_omitted_arguments_against_required_schema`, `test_tool_timeout_returns_without_waiting_for_the_worker`. A thread still cannot cancel an external side effect. |
| FIX-09 | Corrected | Schema validation uses jsonschema, including `maxLength` and non-finite numbers. Tests: `test_schema_enforces_max_length_and_rejects_unknown_keywords`, `test_schema_rejects_non_finite_numbers`. |
| FIX-10 | Corrected locally | Virtual CharFields receive `max_length`. `llama_cpp` stays optional and is ignored by mypy. Local matrix: Python 3.10, 3.12, and 3.14; Django tests 77 passed on each. Wheels were built and installed outside the checkout. GitHub Actions was not re-run because the work is unpushed. |

## Remaining limits

- SQLite tests cover idempotence, HTTP 409, and stale-worker recovery. Concurrent `select_for_update` checks were run locally on PostgreSQL.
- Tool timeouts cannot guarantee cancellation of an external effect.
- Streaming, RAG, and multi-skill composition stay out of scope.
- Remote CI, audit on GitHub, and a 0.6.0 release still require an authorized push.
