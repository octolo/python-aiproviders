# AI Assistant Contract — django-aiproviders

This document is the reference for AI-generated work on django-aiproviders.

## Absolute rules

- Do not hardcode secrets, credentials, tokens, or API keys
- Keep prompt, widget, and assistant views staff-only
- Escape untrusted content in templates and JavaScript
- Do not send password or hidden field values to providers
- Do not invent unrelated apps or copy documentation from other packages
- Prefer the standard library and existing ProviderKit / Django helpers

## Project

django-aiproviders is the Django integration for the `aiproviders` library.

- `AIProviderModel` is a virtual provider catalog (`managed=False`)
- `Handle` stores prompt traces from the staff prompt view and the provider admin test form
- Admin widget calls `/aiproviders/prompt/`
