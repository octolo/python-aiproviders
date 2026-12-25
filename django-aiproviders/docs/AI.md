# AI Assistant Contract — django-aiproviders

This document is the reference for AI-generated work on django-aiproviders.

## Absolute rules

- Do not hardcode secrets, credentials, tokens, or API keys
- Keep prompt, widget, assistant, and conversation views staff-only
- Escape untrusted content in templates and JavaScript
- Do not send password or hidden field values to providers
- Do not invent unrelated apps or copy documentation from other packages
- Prefer the standard library and existing ProviderKit / Django helpers

## Project

django-aiproviders is the Django integration for the `aiproviders` library.

- `AIProviderModel` is a virtual provider catalog (`managed=False`)
- `Handle` stores technical run traces. Conversation messages live in `Conversation` and `Message`
- The admin widget uses `/aiproviders/conversations/`
- `/aiproviders/prompt/` remains available for the historical prompt page
- `DjangoRegistry` serves published role, skill, and profile revisions
