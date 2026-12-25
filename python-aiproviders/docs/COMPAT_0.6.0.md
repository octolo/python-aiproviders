# Compatibility notes for 0.6.0

These notes cover Lot 2 execution of roles and skills, plus Plan 3
stabilization. The package version is still `0.5.0` until a release is
authorized.

## Historical calls

`provider.prompt("...")` and `prompt(...)` without `assistant_profile`, `role`,
or `skill` keep the previous planner/executor loop. No skill selector is called.

`RunRequest` gained optional `assistant_profile`, `role`, `skill`,
`skill_input`, and `scope`. Existing fields keep their meaning.

`prompt()` payloads stay backward compatible. The historical default remains
`first=False` (compare). When a business definition is used, the payload also
includes `assistant_profile`, `role`, `skill`, and `skill_selection` when those
values exist.

A run budget, model override, or tool list can only restrict the effective
policy. It cannot raise a ceiling or add a provider, model, or tool.

## New statuses

- `requires_input`: a workflow skill is missing structured `skill_input`
- `requires_skill_selection`: the profile is manual or cannot fall back to a
  generic answer

These statuses are functional results. They are not provider failures.

## CLI

```bash
aiproviders prompt --instruction "Analyse ce contrat" \
  --assistant-profile legal_assistant --skill auto \
  --skill-input ./contract.json
```

`--role`, `--skill`, `--assistant-profile`, and `--definitions-dir` are optional.
`--skill-input` reads a local JSON object file.

## Django definitions

Django can store the same role, skill, and profile documents as the Python
registries. `DjangoRegistry` implements the Python `DefinitionRegistry`
contract. Import and export use the shared bundle format.

Apply `0004_conversation_profile_digest_and_more` before using
`DjangoRegistry` or pinned conversations.

Apply `0005_handle_request_fingerprint` before relying on full-payload
idempotence. The migration is additive. Existing Handle rows keep an empty
fingerprint. Those historical rows still compare instruction, requested skill,
and `skill_input`. New turns store a digest of content, backend, `first`,
compare, context, skill, and `skill_input`. The same `request_id` with a
different digest returns HTTP 409.

`POST /aiproviders/conversations/` may include `assistant_profile`. Message
turns may include `skill` and `skill_input`. Responses add profile, role,
skill, and selection fields when a business definition was used. Legacy
conversations without a profile keep the previous planner loop.

A forbidden provider or skill on a pinned conversation is refused with HTTP 403.
The run does not widen the conversation allowlist.

When `AIPROVIDERS_PROFILE_PERMISSION` is set, every message `POST` and every
replay rechecks that permission. Losing the right after the thread was created
returns HTTP 403 before summary or transport. Historical `GET` remains subject
to conversation ownership.

Optional summary ceilings: `AIPROVIDERS_SUMMARY_MAX_TOKENS` and
`AIPROVIDERS_SUMMARY_MAX_COST`. When a conversation policy already has a
ceiling, the summary uses the stricter value.

See [STABILIZATION.md](STABILIZATION.md) for FIX status and remaining limits.
See [RAPPORT_PLAN3_STABILISATION_SECURITE.md](RAPPORT_PLAN3_STABILISATION_SECURITE.md)
for the Plan 3 closure report.

## Limits

Streaming, RAG, and multi-skill composition stay out of scope. SQLite tests do
not demonstrate `select_for_update` isolation.
