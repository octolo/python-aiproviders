# Documentation

- [purpose.md](purpose.md) – Project purpose and goals
- [structure.md](structure.md) – Project structure
- [agent.md](agent.md) – Agent architecture, routing policy, formats, and schemas
- [DEFINITIONS.md](DEFINITIONS.md) – Role, skill, and assistant profile JSON
- [CONVERSATIONS.md](CONVERSATIONS.md) – Django conversation API and migrations
- [COMPAT_0.6.0.md](COMPAT_0.6.0.md) – Roles, skills, and security notes
- [COMPAT_0.5.0.md](COMPAT_0.5.0.md) – Summarization notes
- [COMPAT_0.4.0.md](COMPAT_0.4.0.md) – Conversation model notes
- [COMPAT_0.3.0.md](COMPAT_0.3.0.md) – Agent and router notes
- [COMPAT_0.2.x.md](COMPAT_0.2.x.md) – Early stabilization notes
- [STABILIZATION.md](STABILIZATION.md) – FIX-01 to FIX-10 status, unified execution policy, and limits
- [RAPPORT_PLAN4_POLITIQUE_EXECUTION_UNIFIEE.md](RAPPORT_PLAN4_POLITIQUE_EXECUTION_UNIFIEE.md) – Plan 4 closure report
- [development.md](development.md) – Development guidelines
- [AI.md](AI.md) – AI assistant guidelines

## Quick reference

- Use `python -m pytest` for tests and `python -m ruff check .` for lint
- Use `python -m pip install -e .` from this package directory for local development
- Keep module organization and separation of concerns
- Write code artifacts and documentation in English
- Keep dependencies minimal and prefer the standard library

## Provider guidelines

- All providers inherit from `AIProviderBase` and implement `_run_llm_provider_impl`
- Use ProviderKit for discovery and configuration
- Never hardcode API keys; use provider-specific environment variables
- Use JSON schemas and format templates for structured output
