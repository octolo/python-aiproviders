"""Structural and semantic validation for definition documents."""

from __future__ import annotations

import json
from collections.abc import Mapping
from functools import lru_cache
from importlib.resources import files
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from aiproviders.definitions.canonical import canonical_bytes, canonical_json
from aiproviders.definitions.contracts import (
    AssistantProfileSpec,
    DefinitionRef,
    MemorySpec,
    RoleSpec,
    RoutingSpec,
    SelectionSpec,
    SkillSpec,
    SkillStepSpec,
    freeze_mapping,
)
from aiproviders.definitions.exceptions import DefinitionValidationError
from aiproviders.definitions.limits import (
    BUSINESS_ACTIONS,
    CONTROL_ACTIONS,
    KNOWN_FORMATS,
    KNOWN_ROUTE_KEYS,
    KNOWN_TIERS,
    MAX_BUNDLE_BYTES,
    MAX_BUNDLE_DEFINITIONS,
    MAX_DEFINITION_BYTES,
    MAX_INSTRUCTIONS_BYTES,
    MAX_METADATA_BYTES,
    MAX_SCHEMA_BYTES,
    MAX_SCHEMA_DEPTH,
)
from aiproviders.schema import _ensure_finite_numbers, _ensure_supported_schema

_KIND_SCHEMAS = {
    "role": "role.schema.json",
    "skill": "skill.schema.json",
    "profile": "assistant_profile.schema.json",
    "bundle": "bundle.schema.json",
}


def parse_role(document: Mapping[str, Any]) -> RoleSpec:
    payload = _validated_document("role", document)
    _check_instruction_budget(payload["instructions"], "role")
    _check_metadata(payload.get("metadata"))
    refs = _unique_refs(payload["allowed_skills"], "allowed_skills")
    return RoleSpec(
        schema_version=int(payload["schema_version"]),
        slug=str(payload["slug"]),
        version=int(payload["version"]),
        name=str(payload["name"]),
        description=str(payload["description"]),
        instructions=tuple(str(item) for item in payload["instructions"]),
        allowed_skills=refs,
        metadata=_frozen_object(payload.get("metadata")),
    )


def parse_skill(document: Mapping[str, Any]) -> SkillSpec:
    payload = _validated_document("skill", document)
    _check_instruction_budget(payload["instructions"], "skill")
    _check_metadata(payload.get("metadata"))
    actions = tuple(str(item) for item in payload["allowed_actions"])
    _check_business_actions(actions)
    required = tuple(str(item) for item in payload["required_tools"])
    optional = tuple(str(item) for item in payload["optional_tools"])
    if set(required) & set(optional):
        raise DefinitionValidationError(
            "required_tools and optional_tools must be disjoint"
        )
    steps = tuple(_parse_step(item, actions) for item in payload.get("steps") or [])
    _check_workflow_steps(str(payload["mode"]), steps, str(payload["output_type"]))
    input_schema = _validated_nested_schema(payload.get("input_schema"), "input_schema")
    output_schema = _validated_nested_schema(
        payload.get("output_schema"), "output_schema"
    )
    if output_schema is not None and str(payload["output_type"]) != "json":
        raise DefinitionValidationError("output_schema requires output_type json")
    return SkillSpec(
        schema_version=int(payload["schema_version"]),
        slug=str(payload["slug"]),
        version=int(payload["version"]),
        name=str(payload["name"]),
        description=str(payload["description"]),
        mode=str(payload["mode"]),
        instructions=tuple(str(item) for item in payload["instructions"]),
        allowed_actions=actions,
        required_tools=required,
        optional_tools=optional,
        output_type=str(payload["output_type"]),
        steps=steps,
        input_schema=freeze_mapping(input_schema),
        output_schema=freeze_mapping(output_schema),
        metadata=_frozen_object(payload.get("metadata")),
    )


def parse_profile(document: Mapping[str, Any]) -> AssistantProfileSpec:
    payload = _validated_document("profile", document)
    _check_metadata(payload.get("metadata"))
    selection = payload["selection"]
    routing = payload.get("routing") or {}
    memory = payload.get("memory") or {}
    _check_routes(routing.get("routes") or {})
    return AssistantProfileSpec(
        schema_version=int(payload["schema_version"]),
        slug=str(payload["slug"]),
        version=int(payload["version"]),
        name=str(payload["name"]),
        description=str(payload["description"]),
        role=_parse_ref(payload["role"]),
        skills=_unique_refs(payload["skills"], "skills"),
        selection=SelectionSpec(
            mode=str(selection["mode"]),
            min_confidence=float(selection["min_confidence"]),
            allow_no_skill=bool(selection["allow_no_skill"]),
        ),
        tools=tuple(str(item) for item in payload.get("tools") or []),
        routing=RoutingSpec(
            allowed_providers=_optional_tuple(routing.get("allowed_providers")),
            routes=_frozen_object(routing.get("routes")),
            max_steps=_optional_int(routing.get("max_steps")),
            max_attempts=_optional_int(routing.get("max_attempts")),
            deadline_seconds=_optional_float(routing.get("deadline_seconds")),
            max_tokens=_optional_int(routing.get("max_tokens")),
            max_cost=_optional_float(routing.get("max_cost")),
        ),
        memory=MemorySpec(
            summarization=bool(memory.get("summarization", True)),
            summary_threshold=_optional_float(memory.get("summary_threshold")),
            min_recent_messages=_optional_int(memory.get("min_recent_messages")),
        ),
        metadata=_frozen_object(payload.get("metadata")),
    )


def parse_bundle(document: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    payload = _validated_document("bundle", document, max_bytes=MAX_BUNDLE_BYTES)
    roles = [role_to_dict(parse_role(item)) for item in payload["roles"]]
    skills = [skill_to_dict(parse_skill(item)) for item in payload["skills"]]
    profiles = [profile_to_dict(parse_profile(item)) for item in payload["profiles"]]
    total = len(roles) + len(skills) + len(profiles)
    if total > MAX_BUNDLE_DEFINITIONS:
        raise DefinitionValidationError("Bundle contains too many definitions")
    return {"roles": roles, "skills": skills, "profiles": profiles}


def role_to_dict(spec: RoleSpec) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": spec.schema_version,
        "slug": spec.slug,
        "version": spec.version,
        "name": spec.name,
        "description": spec.description,
        "instructions": list(spec.instructions),
        "allowed_skills": [item.as_dict() for item in spec.allowed_skills],
    }
    if spec.metadata:
        payload["metadata"] = thaw_metadata(spec.metadata)
    return payload


def skill_to_dict(spec: SkillSpec) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": spec.schema_version,
        "slug": spec.slug,
        "version": spec.version,
        "name": spec.name,
        "description": spec.description,
        "mode": spec.mode,
        "instructions": list(spec.instructions),
        "allowed_actions": list(spec.allowed_actions),
        "required_tools": list(spec.required_tools),
        "optional_tools": list(spec.optional_tools),
        "output_type": spec.output_type,
    }
    if spec.input_schema is not None:
        payload["input_schema"] = thaw_metadata(spec.input_schema)
    if spec.output_schema is not None:
        payload["output_schema"] = thaw_metadata(spec.output_schema)
    if spec.steps:
        payload["steps"] = [_step_to_dict(step) for step in spec.steps]
    if spec.metadata:
        payload["metadata"] = thaw_metadata(spec.metadata)
    return payload


def profile_to_dict(spec: AssistantProfileSpec) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": spec.schema_version,
        "slug": spec.slug,
        "version": spec.version,
        "name": spec.name,
        "description": spec.description,
        "role": spec.role.as_dict(),
        "skills": [item.as_dict() for item in spec.skills],
        "selection": {
            "mode": spec.selection.mode,
            "min_confidence": spec.selection.min_confidence,
            "allow_no_skill": spec.selection.allow_no_skill,
        },
        "tools": list(spec.tools),
        "routing": _routing_to_dict(spec.routing),
        "memory": _memory_to_dict(spec.memory),
    }
    if spec.metadata:
        payload["metadata"] = thaw_metadata(spec.metadata)
    return payload


def _frozen_object(value: Any) -> Mapping[str, Any]:
    frozen = freeze_mapping(value if isinstance(value, Mapping) else {})
    if frozen is None:
        raise DefinitionValidationError("Expected a JSON object")
    return frozen


def thaw_metadata(value: Mapping[str, Any]) -> dict[str, Any]:
    from aiproviders.definitions.contracts import thaw_value

    thawed = thaw_value(value)
    if not isinstance(thawed, dict):
        raise DefinitionValidationError("Expected a JSON object")
    return thawed


def _validated_document(
    kind: str, document: Mapping[str, Any], *, max_bytes: int = MAX_DEFINITION_BYTES
) -> dict[str, Any]:
    if not isinstance(document, Mapping):
        raise DefinitionValidationError(f"{kind} definition must be a JSON object")
    payload = json.loads(canonical_json(dict(document)))
    encoded = canonical_bytes(payload)
    if len(encoded) > max_bytes:
        raise DefinitionValidationError(f"{kind} definition exceeds {max_bytes} bytes")
    try:
        _ensure_finite_numbers(payload, "$")
    except Exception as exc:
        raise DefinitionValidationError(str(exc)) from exc
    schema = _load_schema(kind)
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(payload), key=lambda item: list(item.path))
    if errors:
        error = errors[0]
        path = "$" + "".join(
            f"[{part}]" if isinstance(part, int) else f".{part}" for part in error.path
        )
        raise DefinitionValidationError(f"{kind} {path}: {error.message}")
    return payload


@lru_cache(maxsize=8)
def _load_schema(kind: str) -> dict[str, Any]:
    name = _KIND_SCHEMAS[kind]
    raw = (
        files("aiproviders.definitions")
        .joinpath("schemas")
        .joinpath(name)
        .read_text(encoding="utf-8")
    )
    schema = json.loads(raw)
    try:
        _ensure_supported_schema(schema, "$")
        Draft202012Validator.check_schema(schema)
    except (SchemaError, Exception) as exc:
        raise DefinitionValidationError(f"Invalid {kind} schema: {exc}") from exc
    return schema


def _parse_ref(value: Mapping[str, Any]) -> DefinitionRef:
    return DefinitionRef(slug=str(value["slug"]), version=int(value["version"]))


def _unique_refs(values: list[Any], label: str) -> tuple[DefinitionRef, ...]:
    refs: list[DefinitionRef] = []
    seen: set[tuple[str, int]] = set()
    for item in values:
        ref = _parse_ref(item)
        key = (ref.slug, ref.version)
        if key in seen:
            raise DefinitionValidationError(
                f"{label} contains duplicate reference {ref}"
            )
        seen.add(key)
        refs.append(ref)
    return tuple(refs)


def _check_instruction_budget(instructions: list[Any], label: str) -> None:
    size = sum(len(str(item).encode("utf-8")) for item in instructions)
    if size > MAX_INSTRUCTIONS_BYTES:
        raise DefinitionValidationError(
            f"{label} instructions exceed {MAX_INSTRUCTIONS_BYTES} bytes"
        )


def _check_metadata(metadata: Any) -> None:
    if metadata in (None, {}):
        return
    if not isinstance(metadata, Mapping):
        raise DefinitionValidationError("metadata must be an object")
    if len(canonical_bytes(dict(metadata))) > MAX_METADATA_BYTES:
        raise DefinitionValidationError(f"metadata exceeds {MAX_METADATA_BYTES} bytes")


def _check_business_actions(actions: tuple[str, ...]) -> None:
    for action in actions:
        if action in CONTROL_ACTIONS:
            raise DefinitionValidationError(
                f"Control action {action!r} cannot be a skill action"
            )
        if action not in BUSINESS_ACTIONS:
            raise DefinitionValidationError(f"Unknown action {action!r}")


def _parse_step(
    item: Mapping[str, Any], allowed_actions: tuple[str, ...]
) -> SkillStepSpec:
    action = str(item["action"])
    if action not in allowed_actions:
        raise DefinitionValidationError(
            f"Step {item['id']!r} uses action {action!r} outside allowed_actions"
        )
    output_type = str(item["output_type"])
    if output_type not in KNOWN_FORMATS:
        raise DefinitionValidationError(f"Unknown output_type {output_type!r}")
    instructions = tuple(str(part) for part in item.get("instructions") or [])
    _check_instruction_budget(list(instructions), f"step {item['id']}")
    tier = item.get("tier")
    if tier is not None and str(tier) not in KNOWN_TIERS:
        raise DefinitionValidationError(f"Unknown tier {tier!r}")
    return SkillStepSpec(
        id=str(item["id"]),
        action=action,
        output_type=output_type,
        result_key=str(item["result_key"]),
        instructions=instructions,
        tier=str(tier) if tier is not None else None,
    )


def _check_workflow_steps(
    mode: str, steps: tuple[SkillStepSpec, ...], output_type: str
) -> None:
    if mode != "workflow":
        return
    ids = [step.id for step in steps]
    keys = [step.result_key for step in steps]
    if len(ids) != len(set(ids)):
        raise DefinitionValidationError("Workflow step ids must be unique")
    if len(keys) != len(set(keys)):
        raise DefinitionValidationError("Workflow result_key values must be unique")
    if steps[-1].output_type != output_type:
        raise DefinitionValidationError(
            "Workflow output_type must match the last step output_type"
        )


def _validated_nested_schema(schema: Any, label: str) -> dict[str, Any] | None:
    if schema is None:
        return None
    if not isinstance(schema, Mapping):
        raise DefinitionValidationError(f"{label} must be an object")
    payload = dict(schema)
    if len(canonical_bytes(payload)) > MAX_SCHEMA_BYTES:
        raise DefinitionValidationError(f"{label} exceeds {MAX_SCHEMA_BYTES} bytes")
    _check_schema_depth(payload, 1, label)
    try:
        _ensure_supported_schema(payload, f"$.{label}")
        _ensure_finite_numbers(payload, f"$.{label}")
        Draft202012Validator.check_schema(payload)
    except Exception as exc:
        raise DefinitionValidationError(f"{label}: {exc}") from exc
    return payload


def _check_schema_depth(value: Any, depth: int, label: str) -> None:
    if depth > MAX_SCHEMA_DEPTH:
        raise DefinitionValidationError(f"{label} exceeds max depth {MAX_SCHEMA_DEPTH}")
    if isinstance(value, Mapping):
        for item in value.values():
            _check_schema_depth(item, depth + 1, label)
    elif isinstance(value, list):
        for item in value:
            _check_schema_depth(item, depth + 1, label)


def _check_routes(routes: Mapping[str, Any]) -> None:
    for name, route in routes.items():
        if name not in KNOWN_ROUTE_KEYS:
            raise DefinitionValidationError(f"Unknown routing key {name!r}")
        if not isinstance(route, Mapping):
            raise DefinitionValidationError(f"Route {name!r} must be an object")


def _optional_tuple(value: Any) -> tuple[str, ...] | None:
    if value is None:
        return None
    return tuple(str(item) for item in value)


def _optional_int(value: Any) -> int | None:
    return None if value is None else int(value)


def _optional_float(value: Any) -> float | None:
    return None if value is None else float(value)


def _step_to_dict(step: SkillStepSpec) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": step.id,
        "action": step.action,
        "output_type": step.output_type,
        "result_key": step.result_key,
    }
    if step.instructions:
        payload["instructions"] = list(step.instructions)
    if step.tier:
        payload["tier"] = step.tier
    return payload


def _routing_to_dict(routing: RoutingSpec) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if routing.allowed_providers is not None:
        payload["allowed_providers"] = list(routing.allowed_providers)
    if routing.routes:
        payload["routes"] = thaw_metadata(routing.routes)
    for key in (
        "max_steps",
        "max_attempts",
        "deadline_seconds",
        "max_tokens",
        "max_cost",
    ):
        value = getattr(routing, key)
        if value is not None:
            payload[key] = value
    return payload


def _memory_to_dict(memory: MemorySpec) -> dict[str, Any]:
    payload: dict[str, Any] = {"summarization": memory.summarization}
    if memory.summary_threshold is not None:
        payload["summary_threshold"] = memory.summary_threshold
    if memory.min_recent_messages is not None:
        payload["min_recent_messages"] = memory.min_recent_messages
    return payload
