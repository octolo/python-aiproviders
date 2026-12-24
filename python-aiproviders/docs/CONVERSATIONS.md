# Conversation policy (Lot C)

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

A running conversation returns HTTP 409. Quotas return HTTP 403. A second submit of the same `request_id` is idempotent.
