# Stabilization status

The packages are at `0.6.0`. Publication still requires an authorized tag.
The notes below describe the current security and recovery behavior. No paid
API is required for the automated checks.

## FIX-01 to FIX-10

| ID | Status | Evidence |
|---|---|---|
| FIX-01 | Corrected | Allowlists apply before selector, planner, compare, and summary. Empty lists deny every provider. Tests: `test_r01_explicit_router_never_calls_blocked_provider_for_selector`, `test_r03_compare_never_calls_a_provider_outside_the_allowlist`, `test_compare_mode_honors_allowlist`, `test_empty_env_allowlist_calls_nobody`, `test_r35_summary_is_not_called_for_a_forbidden_backend`. |
| FIX-02 | Corrected | `Agent.run` still resolves `RunRequest.intent`. A forced intent does not skip a required skill. Tests: `test_direct_agent_run_honors_request_intent_without_planner`, `test_r19_forced_intent_does_not_bypass_required_skill`, `test_r21_instructions_skill_keeps_declared_text_format`. |
| FIX-03 | Corrected | Effective ceilings are the minimum of defined values. Zero is a real ceiling. Tests: `test_r11_run_budget_cannot_raise_policy_ceiling`, `test_r12_zero_token_budget_blocks_before_transport`, `test_r13_rendered_role_prompt_is_blocked_before_transport`, `test_r14_next_call_cost_above_remaining_is_refused_before_transport`. |
| FIX-04 | Corrected | Turns reserve a run, store a request fingerprint, and finalize under a short transaction. A failure after the LLM returns marks the Handle failed and unlocks the conversation. Tests: `test_r37_same_request_id_with_different_backend_is_conflict`, `test_r38_identical_replay_does_not_consume_quota`, `test_idempotent_replay_returns_original_without_second_call`, `test_finalize_failure_marks_the_run_failed_and_unlocks`. |
| FIX-05 | Corrected | `save_summary` rejects stale coverage. Hide is refused while a run is active. PostgreSQL concurrency tests passed locally. Tests: `test_save_summary_locks_and_rejects_stale_coverage`, `test_r33_hide_is_rejected_while_a_run_is_active`, `test_postgres_stale_summary_is_rejected_after_hide`. |
| FIX-06 | Corrected | Traces record the model actually used. Test: `test_trace_records_the_model_actually_used`. |
| FIX-07 | Corrected | Compaction uses the model window when known, a conservative configured cap otherwise, and an explicit summary budget. Tests: `test_r34_model_window_caps_the_configured_context`, `test_compact_respects_threshold_unless_forced`, `test_r36_summary_usage_is_persisted_on_the_summary_row`. |
| FIX-08 | Corrected with a remaining tool limit | Empty tool allowlists deny every tool. Non-idempotent timeouts are not retried. Tests: `test_r29_empty_tool_allowlist_never_calls_the_tool`, `test_r30_non_idempotent_timeout_is_not_retried`. A thread still cannot cancel an external side effect. |
| FIX-09 | Corrected | Schema validation still uses jsonschema. Selector `null`/`null` is a usable result. Tests: `test_schema_enforces_max_length_and_rejects_unknown_keywords`, `test_r23_null_skill_choice_is_usable_through_real_dispatch`. |
| FIX-10 | Corrected locally | Full audit is blocking. Django dependency audit installs the local wheels. Typing includes `tests/settings.py`. PostgreSQL CI is declared. Local matrix: Python 3.12 / Django 5.2, Python 3.10 / Django 4.2, and Python 3.14 / Django 5.2. Wheels were installed outside the checkout. This page records those local checks. |

## Security decisions

- `None` means unconstrained. An empty allowlist denies every candidate.
- Effective policy is bound before skill selection, planner, tools, compare, and summary.
- A caller budget can only lower a policy ceiling.
- `allow_no_skill=false` requires a selected skill, including when the intent is forced.
- An instructions skill keeps its declared output format.
- Django rechecks `user_can_use_profile` on every message `POST` and on replay.
- Snapshot `None` reloads history. Snapshot `[]` stays empty.
- Apply `0005_handle_request_fingerprint` before relying on full-payload replay.

## Remaining limits

- SQLite tests cover idempotence, HTTP 409, and stale-worker recovery. Concurrent `select_for_update` checks passed locally on PostgreSQL 17.11.
- Tool timeouts cannot guarantee cancellation of an external effect.
- Monetary ceilings are local estimates. Unknown cost is stored as unknown, never as zero.
- Streaming, RAG, and multi-skill composition stay out of scope.
- Publication of `0.6.0` still requires an authorized `v0.6.0` tag.

## Unified execution policy

One effective policy is resolved before selector, planner, tools, compare,
summary, and transport. `merge_policies` intersects allowlists and keeps the
strictest defined ceiling. `None` stays unconstrained, an empty allowlist
denies every candidate, and `0` is a real ceiling.

The same contract covers Agent, an explicit or inherited Router, `prompt()`,
`provider.prompt()`, CLI, and Django conversation turns. A run copies the
policy. It does not write a temporary allowlist back onto `Agent.policy`,
caller collections, or a shared Router.

`max_output_tokens` is sent to adapters that can enforce it. A strict budget
refuses a transport that cannot impose that ceiling. The monetary reserve uses
the same output cap that is sent. A response that exceeds the requested cap is
kept and marked `budget_exhausted`. Local prices do not guarantee the billed
invoice.

`max_attempts` remains a per-call Router cap. `max_steps=0` performs no
agentic call. Compare shares one envelope and one deadline. Django applies
the conversation turn ceiling to pre-summary, the business run, and
post-summary, unless `summary_budget_independent` is set on the conversation
policy. Summary Handles do not take ownership of the active turn.
