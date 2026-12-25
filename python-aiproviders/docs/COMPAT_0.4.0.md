# Compatibility notes for 0.4.0

These notes cover the conversation models and API.

## Durable conversations

`Conversation`, `Message`, and `ConversationSummary` store the discussion. `Handle` stays a technical run trace. New conversational turns no longer depend on the client sending the full history.

The historical `Handle.conversation` text field is preserved. New runs also set nullable `conversation_ref`, `triggering_message`, `run_id`, `request_id`, and `status`.

## Access

The owner is the authenticated Django user. `AIPROVIDERS_CONVERSATION_SCOPE` may add a scope string. A conversation without an owner is rejected. Another staff account cannot read or continue someone else's conversation.

## Transition

`/aiproviders/prompt/` remains available and returns a deprecation notice on JSON POST. Old Handle rows are not regrouped into conversations.

Apply the package migration `0002_handle_error_handle_request_id_handle_run_id_and_more` before using the new routes against an existing database.
