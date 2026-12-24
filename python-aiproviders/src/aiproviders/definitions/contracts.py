"""Immutable definition contracts for roles, skills, and assistant profiles."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any


def freeze_mapping(value: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    if value is None:
        return None
    return MappingProxyType({key: freeze_value(item) for key, item in value.items()})


def freeze_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {key: freeze_value(item) for key, item in value.items()}
        )
    if isinstance(value, list | tuple):
        return tuple(freeze_value(item) for item in value)
    return value


def thaw_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: thaw_value(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [thaw_value(item) for item in value]
    return value


@dataclass(frozen=True)
class DefinitionRef:
    slug: str
    version: int

    def as_dict(self) -> dict[str, Any]:
        return {"slug": self.slug, "version": self.version}

    def __str__(self) -> str:
        return f"{self.slug}@{self.version}"


@dataclass(frozen=True)
class DefinitionScope:
    namespace: str = "default"
    include_builtin: bool = True


@dataclass(frozen=True)
class SkillStepSpec:
    id: str
    action: str
    output_type: str
    result_key: str
    instructions: tuple[str, ...] = ()
    tier: str | None = None


@dataclass(frozen=True)
class RoleSpec:
    schema_version: int
    slug: str
    version: int
    name: str
    description: str
    instructions: tuple[str, ...]
    allowed_skills: tuple[DefinitionRef, ...]
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    @property
    def ref(self) -> DefinitionRef:
        return DefinitionRef(self.slug, self.version)


@dataclass(frozen=True)
class SkillSpec:
    schema_version: int
    slug: str
    version: int
    name: str
    description: str
    mode: str
    instructions: tuple[str, ...]
    allowed_actions: tuple[str, ...]
    required_tools: tuple[str, ...]
    optional_tools: tuple[str, ...]
    output_type: str
    steps: tuple[SkillStepSpec, ...] = ()
    input_schema: Mapping[str, Any] | None = None
    output_schema: Mapping[str, Any] | None = None
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    @property
    def ref(self) -> DefinitionRef:
        return DefinitionRef(self.slug, self.version)


@dataclass(frozen=True)
class SelectionSpec:
    mode: str
    min_confidence: float
    allow_no_skill: bool


@dataclass(frozen=True)
class RoutingSpec:
    allowed_providers: tuple[str, ...] | None = None
    routes: Mapping[str, Mapping[str, Any]] = field(
        default_factory=lambda: MappingProxyType({})
    )
    max_steps: int | None = None
    max_attempts: int | None = None
    deadline_seconds: float | None = None
    max_tokens: int | None = None
    max_cost: float | None = None


@dataclass(frozen=True)
class MemorySpec:
    summarization: bool = True
    summary_threshold: float | None = None
    min_recent_messages: int | None = None


@dataclass(frozen=True)
class AssistantProfileSpec:
    schema_version: int
    slug: str
    version: int
    name: str
    description: str
    role: DefinitionRef
    skills: tuple[DefinitionRef, ...]
    selection: SelectionSpec
    tools: tuple[str, ...] = ()
    routing: RoutingSpec = field(default_factory=RoutingSpec)
    memory: MemorySpec = field(default_factory=MemorySpec)
    metadata: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    @property
    def ref(self) -> DefinitionRef:
        return DefinitionRef(self.slug, self.version)


@dataclass(frozen=True)
class ResolvedAssistant:
    profile_ref: DefinitionRef | None
    role_ref: DefinitionRef
    profile_digest: str | None
    role_digest: str
    role: RoleSpec
    profile: AssistantProfileSpec | None
    candidate_skills: tuple[SkillSpec, ...]
    allowed_providers: frozenset[str] | None
    allowed_tools: frozenset[str] | None
    max_tokens: int | None
    max_cost: float | None
    max_steps: int | None
    deadline_seconds: float | None
    selected_skill: SkillSpec | None = None
    selected_skill_digest: str | None = None
    selection_mode: str = "none"
    selection_confidence: float | None = None


@dataclass(frozen=True)
class ResolvedSkill:
    skill: SkillSpec
    digest: str
    input: Mapping[str, Any] | None = None
    selection_mode: str = "explicit"
    confidence: float | None = None
