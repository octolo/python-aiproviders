# Conversation policy

These decisions apply to the Django conversation API.

## Owner and scope

The conversation owner is the authenticated Django user. Every read, write, resume, and summary is limited to that owner.

A deployment may add a scope string through `AIPROVIDERS_CONVERSATION_SCOPE(request)`. When the hook is set, the conversation scope must match. The hook never replaces the owner check.

A conversation without an owner is rejected by the staff widget and the conversation API.

Staff status alone does not grant access to another user's conversation.

## Rights

- Create, list, read, continue, rename, archive, export, and delete: owner only, and staff for the current widget routes.
- Optional `AIPROVIDERS_CONVERSATION_PERMISSION` and `AIPROVIDERS_TRACE_PERMISSION` separate conversation access from technical Handle logs.
- Optional quotas: `AIPROVIDERS_MAX_CONVERSATIONS_PER_USER` and `AIPROVIDERS_MAX_MESSAGES_PER_CONVERSATION`.
- The client sends `conversation_id`, the new message, and an optional `request_id`. The server loads history from the store.
- System roles are written only by the server.

## Retention

Retention stays a deployment choice. When `AIPROVIDERS_CONVERSATION_RETENTION_DAYS` or `AIPROVIDERS_TRACE_RETENTION_DAYS` is set, `python manage.py purge_expired_ai_data` deletes the expired rows. Without those settings the command is a no-op.

Owners can export one conversation through `GET /aiproviders/conversations/<id>/export/`. Deleting a conversation remains an explicit owner action.

Summaries never replace original messages. `Handle` remains a technical run trace and is not the message store.

When the packed context crosses 70% of the usable window, the service summarizes the uncovered prefix with `conversation_summary` on the `light` tier. The summary is injected as untrusted data. A failed summary keeps the previous coverage. `python manage.py summarize_conversations` runs the same compaction.

## Transition

The historical `/aiproviders/prompt/` facade stays available. New widget turns use the conversation API. Old `Handle` rows are not regrouped into conversations unless a reliable conversation key already exists.

Ordered LLM and tool attempts are stored on `HandleStep` and copied into `Handle.response["traces"]`.

## Migration and rollback

Apply `0002_handle_error_handle_request_id_handle_run_id_and_more` after backing up the database. The migration is additive: existing `Handle` rows keep their instruction, conversation text, context, and response. New `Conversation`, `Message`, and `ConversationSummary` tables start empty.

To roll back, reverse that migration to `0001_initial`. Conversation rows created after the upgrade are dropped with the new tables. Historical `Handle` traces remain. Do not reverse if those new conversations must be kept.

Apply `0003_handlestep` after `0002`. It only adds the `HandleStep` table. Reverse that migration to drop the steps. Existing Handle JSON traces stay in `Handle.response`.

Apply `0004_conversation_profile_digest_and_more` after `0003`. It adds the role, skill, and profile tables plus nullable conversation and Handle references. Existing conversations and Handle rows stay intact and unpinned until an authorized `PATCH` attaches a profile. Reverse that migration to drop the new tables and reference fields.

Apply `0005_handle_request_fingerprint` after `0004`. It adds `Handle.request_fingerprint`. Existing Handle rows keep an empty fingerprint and continue to match on instruction, requested skill, and `skill_input`. New turns store a digest of the full client payload. Reverse that migration to drop the field.

A running conversation returns HTTP 409. Quotas return HTTP 403. A second submit of the same `request_id` is idempotent and does not consume a new quota. A different payload for that `request_id` is a conflict. Replay still requires the current profile permission. If finalization fails after the provider returns, the Handle is marked failed, the conversation returns to idle, and no assistant message is stored.

Conversation `POST` requests require a CSRF token. A missing token returns HTTP 403.

A forbidden backend or skill is rejected before a provider transport is called. The API returns HTTP 403.

The default test suite uses SQLite. Concurrent locking is also covered on PostgreSQL when `AIPROVIDERS_TEST_POSTGRES=1` is set. SQLite alone cannot prove `select_for_update` isolation.

## Assistant profiles

`POST /aiproviders/conversations/` accepts an optional `assistant_profile` slug, `slug@version`, or `{slug, version}`. A slug without a version is resolved once to the latest published revision, then the exact profile, role, version, and digest are stored. Later profile publications do not change that pin.

`GET /aiproviders/profiles/` returns the public catalog: names, descriptions, role, selection mode, and skill names. Instructions and secrets stay out of that response.

`POST /aiproviders/conversations/<id>/messages/` accepts `skill` (`auto`, `none`, a slug, or `slug@version`) and `skill_input`. The selected skill is stored on the Handle for that turn. The next turn can choose another authorized skill. A workflow missing required input returns `requires_input` without running the steps.

A conversation created without a profile keeps the legacy planner loop. A profile can be attached later with `PATCH` and `assistant_profile` only while the thread is still unpinned.

The summarizer still runs `conversation_summary` without role or skill instructions. Profile memory and provider limits copied onto the conversation remain in force. `pin_profile` intersects allowlists and keeps the strictest ceilings. The usable window is the minimum of the configured cap and the known candidate model windows. An unknown model window keeps the conservative configured cap.

The conversation turn ceiling covers pre-summary passes, the business run, and post-summary compaction. Passes share one remaining envelope. If nothing remains, post-summary is skipped and the original history is kept. An invalid or stale summary still records a Handle with the measured usage. Summary Handles do not replace the active turn Handle.

When `AIPROVIDERS_PROFILE_PERMISSION` is configured, message `POST` rechecks that permission after the conversation is resolved and before Handle reservation, summary, or transport.
