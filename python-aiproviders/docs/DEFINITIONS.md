# Role, skill, and assistant profile definitions

AIProviders executes business assistants from versioned JSON definitions.
`Agent.run`, the CLI, and Django storage use the same role, skill, and profile
contracts. The package version remains `0.5.0` until a release is authorized.

The same JSON documents are the source of truth for the Python package and for
Django. Definitions never grant extra providers, tools, or data access.

## Vocabulary

| Object | Responsibility |
|---|---|
| Role | Business posture, method, and response style |
| Skill | Task-specific instructions and/or a bounded action workflow |
| Assistant profile | Role, allowed skills, tools, routing, and memory policy |
| Action | Existing generic LLM operation such as `extract` or `analyze` |
| Tool | Server-registered callable; never code embedded in JSON |

A business `RoleSpec` is unrelated to `Message.role` (`user`, `assistant`, `system`).

## Identity and versioning

- `schema_version` is the document format (currently `1`).
- `version` is the business revision, an integer `>= 1`.
- `slug` matches `^[a-z][a-z0-9_]{0,62}$`.
- A pair `(slug, version)` is immutable inside a namespace.
- Dependencies are explicit refs `{"slug": "...", "version": 1}`.
- Changing a published definition requires a new `version`.
- Latest lookup is allowed only when the caller provides a slug without a version.
  The resolved ref must then be stored. A pinned ref never upgrades silently.

Content digests are SHA-256 hashes of canonical JSON: UTF-8, sorted keys, no
insignificant whitespace, no `NaN`.

## Bounds

| Bound | Value |
|---|---|
| Name | 1–150 characters |
| Description | 1–500 characters |
| Instruction item | 1–4000 characters |
| Instructions total | 32 KiB |
| Skills per role or profile | 100 |
| Workflow steps | 32 |
| Metadata | 4 KiB |
| Nested schema | 32 KiB, depth 16 |
| Definition document | 256 KiB |
| Bundle | 1 MiB, 200 definitions |

Unknown fields are rejected (`additionalProperties: false`). Extensions belong
in optional `metadata`, which has no operational effect.

## Roles

A role lists the skills it may use. That list is a functional restriction, not
an authorization to call a provider or a tool. A profile cannot add a skill
absent from the role.

See `src/aiproviders/definitions/defaults/roles/lawyer.json`.

## Skills

`mode` is `instructions` or `workflow`.

- `allowed_actions` contains business actions only. Control actions
  `planner`, `skill_selector`, and `conversation_summary` are rejected.
- `required_tools` and `optional_tools` are disjoint identifiers.
- Workflow `steps` run in list order. Step ids and `result_key` values are unique.
- `output_schema` requires `output_type: json`.
- Nested JSON Schemas cannot use remote `$ref` values. Validation never fetches
  a network resource.

`input_schema` applies to structured `skill_input`, not to the free-text user
message. Missing required input returns `requires_input` before generation.

Builtin examples:

- `skills/general_chat.json` — instructions, no tool
- `skills/legal_drafting.json` — instructions
- `skills/contract_analysis.json` — workflow
- `skills/code_review.json` — workflow

## Profiles

A profile pins one role revision and a subset of that role's skills.

- `selection.mode`: `auto`, `manual`, or `none`
- `selection.allow_no_skill` is explicit
- `tools` is the profile allowlist; an empty list means no tools
- `routing.allowed_providers` intersects the application allowlist; an empty
  intersection is an error, never “all providers”
- Routing and memory values are constraints, not unrestricted kwargs

Builtin profiles:

- `profiles/general_assistant.json` — no tool
- `profiles/legal_assistant.json`
- `profiles/developer_assistant.json`

## Filesystem layout

```text
defaults/roles/*.json
defaults/skills/*.json
defaults/profiles/*.json
```

Application directories may use the same folders, `slug.vN.json` names, or a
namespace folder:

```text
ai_definitions/roles/lawyer.json
ai_definitions/cabinet/skills/contract_analysis.v1.json
ai_definitions/bundle.json
```

Identity is read from the document, not from the filename. The loader walks
only configured roots, rejects path escape and symlinks that leave the root,
and validates every reference after the files are read.

Lookup order is the requested namespace, then `builtin` when
`include_builtin=True`. A local revision shadows a builtin with the same slug
and version for that namespace. The builtin copy remains readable from the
`builtin` namespace.

## Python usage

```python
from aiproviders.definitions import FilesystemRegistry, ProfileResolver

registry = FilesystemRegistry(
    include_builtin=True,
    directories=["./ai_definitions"],
)
resolved = ProfileResolver(registry).resolve(
    assistant_profile="legal_assistant",
    skill="contract_analysis",
)
print(resolved.role_ref, resolved.selected_skill.ref, resolved.role_digest)
```

Resolve a role without a profile:

```python
resolved = ProfileResolver(registry).resolve(role="lawyer", skill="none")
```

`FilesystemRegistry` is read-only. Tests and scripts can publish into
`InMemoryRegistry`. Cross-scope lookups raise a generic access error that does
not reveal the other namespace.

## Resolver policy

Candidates are:

```text
role.allowed_skills
∩ profile.skills          (when a profile is used)
∩ application skill allowlist
∩ active visible versions
```

A skill whose `required_tools` are missing from the authorized or registered
tool sets is ineligible. Empty allowlists never mean unrestricted access.

Explicit skills must belong to the candidate set. `skill="auto"` presents the
short catalog to `SkillSelector`. `skill="none"` is accepted only when the
profile allows it.

Providers, tools, token caps, cost caps, and deadlines are intersections or
minima of the application and profile policies.

## Agent execution

`Agent.run` and `provider.prompt()` resolve a profile or role when those fields
are present. Historical calls without role, profile, or skill keep the previous
planner loop.

- Explicit skill: no selector call
- Auto: selector sees slug, version, name, description, and required inputs
- Instructions mode: planner actions are limited to `allowed_actions`
- An instructions skill keeps its declared output format
- Workflow mode: steps run in declared order; model `next` is ignored
- Missing `skill_input` returns `requires_input` before any workflow call
- `allow_no_skill=false` requires a selected skill, even when the intent is forced
- A selector answer with `skill_slug=null` and `skill_version=null` is a valid
  "no skill" choice when the profile allows it

Role and skill instructions are appended to the trusted system prompt. User
text, conversation, and summaries stay in the untrusted user/context payload.
The memory summarizer does not receive the business role or current skill.

## Django storage

Django stores one row per `(namespace, slug, version)` for roles, skills, and
profiles. The canonical JSON and SHA-256 digest are the source of truth.
`RoleSkill` and `ProfileSkill` mirror the published references.

```python
from django_aiproviders.registry import DjangoRegistry
from aiproviders.agent import Agent

registry = DjangoRegistry(namespace="default")
agent = Agent(provider=provider, router=router, registry=registry)
```

Runtime reads published and active revisions only. Drafts stay editable.
A published revision is immutable; change it by duplicating the next version.
Retirement keeps historical rows and conversation references.

```bash
python manage.py import_ai_definitions --builtin --dry-run
python manage.py import_ai_definitions --directory ./ai_definitions
python manage.py import_ai_definitions --file ./assistant_bundle.json --dry-run
python manage.py export_ai_definitions --output ./assistant_bundle.json
```

Import is transactional. The same identity and digest is skipped. The same
identity with a different digest is a conflict. `--builtin` never overwrites a
custom revision. Export writes the canonical documents only: no API keys,
handlers, or conversation data.

Admin screens for roles, skills, and profiles require `view_definition`,
`change_definition`, or `publish_definition`. The queryset is limited to the
configured `AIPROVIDERS_DEFINITION_NAMESPACE` plus `builtin`.

Apply `0004_conversation_profile_digest_and_more` before using these models.
The migration is additive: existing conversations and Handle rows stay intact.

## Conversations

Create a thread with a pinned profile:

```http
POST /aiproviders/conversations/
{"title": "Contract review", "assistant_profile": {"slug": "legal_assistant", "version": 1}}
```

Each turn may send `skill` and `skill_input`. The Handle stores the profile,
role, and skill revisions used for that run.

## Current limits

- Tool presence is checked against the provider registry at resolution time.
- A unique remaining candidate is not selected automatically.
- SQLite and filesystem loaders do not replace Django publication transactions.
- Admin capability warnings inspect configured providers. They do not fake a live model check when no provider is ready.
- SQLite tests do not demonstrate `select_for_update` isolation. PostgreSQL
  concurrency checks run when `AIPROVIDERS_TEST_POSTGRES=1` is set.
