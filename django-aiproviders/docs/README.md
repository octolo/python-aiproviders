## Assistant Guidelines

This file provides general guidelines for the AI assistant working on this project.

- `AI.md` — condensed reference
- `purpose.md` — project purpose
- `structure.md` — module organization
- `development.md` — development guidelines
- [../../python-aiproviders/docs/CONVERSATIONS.md](../../python-aiproviders/docs/CONVERSATIONS.md) — conversation API, ownership, and migrations

### Quick Reference

- Use pytest and `manage.py check`
- Keep prompt, widget, assistant, and conversation views staff-only
- Recheck conversation ownership and profile permission on every message
- Escape untrusted content in templates and JavaScript
- Do not send password field values to providers
