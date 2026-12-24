import json
from importlib.resources import files
from pathlib import Path

import pytest
from aiproviders.definitions import (
    DefinitionAccessError,
    DefinitionConflictError,
    DefinitionNotFoundError,
    DefinitionRef,
    DefinitionScope,
    DefinitionUnavailableError,
    DefinitionValidationError,
    FilesystemRegistry,
    InMemoryRegistry,
    PolicyResolutionError,
    ProfileResolver,
)
from aiproviders.definitions.canonical import content_digest
from aiproviders.definitions.contracts import thaw_value
from aiproviders.definitions.validation import (
    parse_role,
    parse_skill,
    role_to_dict,
    skill_to_dict,
)


def _load_default(kind: str, name: str) -> dict:
    raw = (
        files("aiproviders.definitions")
        .joinpath("defaults", kind, name)
        .read_text(encoding="utf-8")
    )
    return json.loads(raw)


def _published_registry() -> InMemoryRegistry:
    registry = InMemoryRegistry()
    for name in ("assistant.json", "lawyer.json", "developer.json"):
        registry.publish_role(_load_default("roles", name))
    for name in (
        "general_chat.json",
        "contract_analysis.json",
        "legal_drafting.json",
        "code_review.json",
    ):
        registry.publish_skill(_load_default("skills", name))
    for name in (
        "general_assistant.json",
        "legal_assistant.json",
        "developer_assistant.json",
    ):
        registry.publish_profile(_load_default("profiles", name))
    registry.validate_references()
    return registry


def test_builtin_examples_validate_and_resolve():
    registry = FilesystemRegistry()
    resolved = ProfileResolver(registry).resolve(
        assistant_profile="legal_assistant",
        skill="contract_analysis",
    )
    assert resolved.profile_ref == DefinitionRef("legal_assistant", 1)
    assert resolved.role_ref == DefinitionRef("lawyer", 1)
    assert resolved.selected_skill is not None
    assert resolved.selected_skill.ref == DefinitionRef("contract_analysis", 1)
    assert resolved.selected_skill_digest
    assert resolved.role_digest
    assert {item.slug for item in resolved.candidate_skills} == {
        "contract_analysis",
        "legal_drafting",
    }


def test_role_without_profile_resolves_from_json():
    registry = FilesystemRegistry()
    resolved = ProfileResolver(registry).resolve(role="lawyer", skill="none")
    assert resolved.profile_ref is None
    assert resolved.role.slug == "lawyer"
    assert resolved.selected_skill is None
    assert resolved.selection_mode == "none"


def test_invalid_role_and_skill_are_rejected():
    role = _load_default("roles", "lawyer.json")
    role["extra"] = True
    with pytest.raises(DefinitionValidationError, match="role"):
        parse_role(role)

    skill = _load_default("skills", "legal_drafting.json")
    skill["allowed_actions"] = ["planner"]
    with pytest.raises(DefinitionValidationError, match="Control action"):
        parse_skill(skill)


def test_remote_schema_reference_is_rejected():
    skill = _load_default("skills", "contract_analysis.json")
    skill["input_schema"] = {"$ref": "https://example.invalid/schema.json"}
    with pytest.raises(DefinitionValidationError, match="remote schema"):
        parse_skill(skill)


def test_canonical_digest_is_stable_and_independent_of_key_order():
    role = _load_default("roles", "lawyer.json")
    spec = parse_role(role)
    first = content_digest(role_to_dict(spec))
    reordered = dict(reversed(list(role.items())))
    second = content_digest(role_to_dict(parse_role(reordered)))
    assert first == second
    assert len(first) == 64


def test_nested_definition_values_are_immutable_copies():
    registry = _published_registry()
    role = registry.get_role(DefinitionRef("lawyer", 1))
    with pytest.raises(TypeError):
        role.metadata["domain"] = "changed"  # type: ignore[index]
    copied = role_to_dict(role)
    copied["metadata"]["domain"] = "changed"
    copied["instructions"].append("mutated")
    fresh = registry.get_role(DefinitionRef("lawyer", 1))
    assert fresh.metadata["domain"] == "legal"
    assert "mutated" not in fresh.instructions

    skill = registry.get_skill(DefinitionRef("contract_analysis", 1))
    payload = skill_to_dict(skill)
    payload["input_schema"]["properties"]["document"]["maxLength"] = 1
    thawed = thaw_value(skill.input_schema)
    assert thawed["properties"]["document"]["maxLength"] == 200000


def test_identical_republish_is_reused_and_conflict_is_rejected():
    registry = InMemoryRegistry()
    role = _load_default("roles", "assistant.json")
    first = registry.publish_role(role)
    second = registry.publish_role(role)
    assert first.digest == second.digest
    changed = dict(role)
    changed["description"] = "Autre description suffisamment longue pour rester valide."
    with pytest.raises(DefinitionConflictError):
        registry.publish_role(changed)


def test_missing_inactive_and_pinned_versions():
    registry = _published_registry()
    lawyer_v2 = _load_default("roles", "lawyer.json")
    lawyer_v2["version"] = 2
    lawyer_v2["description"] = (
        "Adopte une méthode d'analyse juridique mise à jour et signale les limites."
    )
    registry.publish_role(lawyer_v2)
    assert registry.resolve_latest("role", "lawyer") == DefinitionRef("lawyer", 2)
    pinned = registry.get_role(DefinitionRef("lawyer", 1))
    assert pinned.version == 1
    registry.deactivate("role", DefinitionRef("lawyer", 1))
    with pytest.raises(DefinitionUnavailableError):
        registry.get_role(DefinitionRef("lawyer", 1))
    with pytest.raises(DefinitionNotFoundError):
        registry.get_skill(DefinitionRef("missing_skill", 1))


def test_scope_cannot_read_another_namespace():
    registry = InMemoryRegistry()
    registry.publish_skill(
        _load_default("skills", "general_chat.json"), namespace="tenant_b"
    )
    registry.publish_role(
        _load_default("roles", "assistant.json"), namespace="tenant_b"
    )
    with pytest.raises(DefinitionAccessError, match="not available in this scope"):
        registry.get_role(
            DefinitionRef("assistant", 1),
            scope=DefinitionScope(namespace="tenant_a", include_builtin=False),
        )


def test_empty_provider_intersection_is_rejected(monkeypatch):
    monkeypatch.delenv("AIPROVIDERS_ALLOWED_PROVIDERS", raising=False)
    registry = FilesystemRegistry()
    resolver = ProfileResolver(registry)
    with pytest.raises(PolicyResolutionError, match="No provider is allowed"):
        resolver.resolve(
            assistant_profile="general_assistant",
            allowed_providers=[],
        )

    profile = _load_default("profiles", "general_assistant.json")
    profile["routing"] = {"allowed_providers": ["openai"]}
    memory = InMemoryRegistry()
    memory.publish_skill(_load_default("skills", "general_chat.json"))
    memory.publish_role(_load_default("roles", "assistant.json"))
    memory.publish_profile(profile)
    memory.validate_references()
    with pytest.raises(PolicyResolutionError, match="No provider is allowed"):
        ProfileResolver(memory).resolve(
            assistant_profile="general_assistant",
            allowed_providers=["scaleway"],
        )


def test_explicit_skill_must_be_in_candidates():
    registry = FilesystemRegistry()
    with pytest.raises(PolicyResolutionError, match="not allowed"):
        ProfileResolver(registry).resolve(
            assistant_profile="legal_assistant",
            skill="code_review",
        )


def test_required_tool_filters_ineligible_skills():
    skill = _load_default("skills", "general_chat.json")
    skill["required_tools"] = ["legal_search"]
    registry = InMemoryRegistry()
    registry.publish_skill(skill)
    role = _load_default("roles", "assistant.json")
    registry.publish_role(role)
    profile = _load_default("profiles", "general_assistant.json")
    profile["tools"] = []
    registry.publish_profile(profile)
    registry.validate_references()
    resolved = ProfileResolver(registry).resolve(assistant_profile="general_assistant")
    assert resolved.candidate_skills == ()


def test_filesystem_rejects_symlink_escape(tmp_path: Path):
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "lawyer.json"
    secret.write_text(
        json.dumps(_load_default("roles", "lawyer.json")), encoding="utf-8"
    )
    root = tmp_path / "defs"
    (root / "roles").mkdir(parents=True)
    (root / "skills").mkdir()
    (root / "profiles").mkdir()
    (root / "roles" / "lawyer.json").symlink_to(secret)
    with pytest.raises(DefinitionValidationError, match="symlink"):
        FilesystemRegistry(include_builtin=False, directories=[root])


def test_filesystem_directory_override_keeps_pinned_builtin(tmp_path: Path):
    root = tmp_path / "defs"
    (root / "roles").mkdir(parents=True)
    (root / "skills").mkdir()
    (root / "profiles").mkdir()
    lawyer = _load_default("roles", "lawyer.json")
    lawyer["name"] = "Assistant juridique local"
    (root / "roles" / "lawyer.v1.json").write_text(json.dumps(lawyer), encoding="utf-8")
    registry = FilesystemRegistry(directories=[root])
    local = registry.get_role(
        DefinitionRef("lawyer", 1),
        scope=DefinitionScope(namespace="default"),
    )
    builtin = registry.get_role(
        DefinitionRef("lawyer", 1),
        scope=DefinitionScope(namespace="builtin", include_builtin=False),
    )
    assert local.name == "Assistant juridique local"
    assert builtin.name == "Assistant juridique"


def test_package_resources_include_schemas_and_defaults():
    package = files("aiproviders.definitions")
    assert package.joinpath("schemas", "role.schema.json").is_file()
    assert package.joinpath("schemas", "skill.schema.json").is_file()
    assert package.joinpath("schemas", "assistant_profile.schema.json").is_file()
    assert package.joinpath("schemas", "bundle.schema.json").is_file()
    assert package.joinpath("defaults", "roles", "lawyer.json").is_file()
    assert package.joinpath("defaults", "skills", "contract_analysis.json").is_file()
    assert package.joinpath("defaults", "profiles", "legal_assistant.json").is_file()
    registry = FilesystemRegistry()
    assert DefinitionRef("legal_assistant", 1) in registry.list_profiles()
