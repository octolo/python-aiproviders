"""Resolve an assistant profile, role, skills, and effective policy."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from typing import Any

from aiproviders.definitions.canonical import content_digest
from aiproviders.definitions.contracts import (
    AssistantProfileSpec,
    DefinitionRef,
    DefinitionScope,
    ResolvedAssistant,
    RoleSpec,
    SkillSpec,
)
from aiproviders.definitions.exceptions import (
    DefinitionValidationError,
    PolicyResolutionError,
)
from aiproviders.definitions.registry import DefinitionRegistry
from aiproviders.definitions.validation import (
    profile_to_dict,
    role_to_dict,
    skill_to_dict,
)
from aiproviders.exceptions import NoTokenError
from aiproviders.fallback import resolve_allowed_providers


class ProfileResolver:
    def __init__(self, registry: DefinitionRegistry) -> None:
        self.registry = registry

    def resolve(
        self,
        *,
        assistant_profile: str | DefinitionRef | None = None,
        role: str | DefinitionRef | None = None,
        skill: str | DefinitionRef | None = None,
        scope: DefinitionScope | None = None,
        allowed_providers: Iterable[str] | None = None,
        allowed_skills: Iterable[str] | None = None,
        allowed_tools: Iterable[str] | None = None,
        registered_tools: Iterable[str] | None = None,
        max_tokens: int | None = None,
        max_cost: float | None = None,
        deadline_seconds: float | None = None,
    ) -> ResolvedAssistant:
        resolved_scope = scope or DefinitionScope()
        profile = self._load_profile(assistant_profile, resolved_scope)
        role_spec = self._load_role(profile, role, resolved_scope)
        candidates = self._candidate_skills(
            role_spec,
            profile,
            resolved_scope,
            allowed_skills=allowed_skills,
            allowed_tools=allowed_tools,
            registered_tools=registered_tools,
            profile_tools=None if profile is None else profile.tools,
        )
        selected, selection_mode = self._select_skill(skill, candidates, profile)
        providers = _intersect_providers(
            allowed_providers,
            None if profile is None else profile.routing.allowed_providers,
        )
        tools = _intersect_tools(
            allowed_tools,
            None if profile is None else profile.tools,
            selected,
        )
        return ResolvedAssistant(
            profile_ref=None if profile is None else profile.ref,
            role_ref=role_spec.ref,
            profile_digest=_digest(
                None if profile is None else profile_to_dict(profile)
            ),
            role_digest=content_digest(role_to_dict(role_spec)),
            role=role_spec,
            profile=profile,
            candidate_skills=tuple(candidates),
            allowed_providers=providers,
            allowed_tools=tools,
            max_tokens=_strictest_int(
                max_tokens, None if profile is None else profile.routing.max_tokens
            ),
            max_cost=_strictest_float(
                max_cost, None if profile is None else profile.routing.max_cost
            ),
            max_steps=None if profile is None else profile.routing.max_steps,
            deadline_seconds=_strictest_float(
                deadline_seconds,
                None if profile is None else profile.routing.deadline_seconds,
            ),
            selected_skill=selected,
            selected_skill_digest=(
                None if selected is None else content_digest(skill_to_dict(selected))
            ),
            selection_mode=selection_mode,
        )

    def bind_skill(
        self,
        resolved: ResolvedAssistant,
        skill: SkillSpec | None,
        *,
        selection_mode: str,
        confidence: float | None = None,
        allowed_tools: Iterable[str] | None = None,
    ) -> ResolvedAssistant:
        profile_tools = None if resolved.profile is None else resolved.profile.tools
        tools = _intersect_tools(allowed_tools, profile_tools, skill)
        digest = None if skill is None else content_digest(skill_to_dict(skill))
        return replace(
            resolved,
            selected_skill=skill,
            selected_skill_digest=digest,
            selection_mode=selection_mode,
            selection_confidence=confidence,
            allowed_tools=tools,
        )

    def _load_profile(
        self,
        assistant_profile: str | DefinitionRef | None,
        scope: DefinitionScope,
    ) -> AssistantProfileSpec | None:
        if assistant_profile is None:
            return None
        ref = _as_ref(assistant_profile, self.registry, "profile", scope)
        return self.registry.get_profile(ref, scope=scope)

    def _load_role(
        self,
        profile: AssistantProfileSpec | None,
        role: str | DefinitionRef | None,
        scope: DefinitionScope,
    ) -> RoleSpec:
        if profile is not None:
            if role is not None:
                requested = _as_ref(role, self.registry, "role", scope)
                if requested != profile.role:
                    raise PolicyResolutionError(
                        "Requested role does not match the assistant profile"
                    )
            return self.registry.get_role(profile.role, scope=scope)
        if role is None:
            raise PolicyResolutionError("An assistant profile or role is required")
        return self.registry.get_role(
            _as_ref(role, self.registry, "role", scope), scope=scope
        )

    def _candidate_skills(
        self,
        role: RoleSpec,
        profile: AssistantProfileSpec | None,
        scope: DefinitionScope,
        *,
        allowed_skills: Iterable[str] | None,
        allowed_tools: Iterable[str] | None,
        registered_tools: Iterable[str] | None,
        profile_tools: tuple[str, ...] | None,
    ) -> list[SkillSpec]:
        refs = list(role.allowed_skills)
        if profile is not None:
            allowed = {(item.slug, item.version) for item in profile.skills}
            refs = [item for item in refs if (item.slug, item.version) in allowed]
        if allowed_skills is not None:
            names = {str(item) for item in allowed_skills}
            refs = [item for item in refs if item.slug in names]
        skills: list[SkillSpec] = []
        authorized_tools = _base_tools(allowed_tools, profile_tools)
        registered = (
            None
            if registered_tools is None
            else {str(item) for item in registered_tools}
        )
        for ref in refs:
            skill = self.registry.get_skill(ref, scope=scope)
            if not _skill_tools_available(skill, authorized_tools, registered):
                continue
            skills.append(skill)
        return skills

    def _select_skill(
        self,
        skill: str | DefinitionRef | None,
        candidates: list[SkillSpec],
        profile: AssistantProfileSpec | None,
    ) -> tuple[SkillSpec | None, str]:
        requested = _normalize_skill_request(skill)
        if requested in (None, "auto", "none"):
            return _select_unspecified(requested, profile)
        for candidate in candidates:
            if _matches_skill(candidate, requested):
                return candidate, "explicit"
        raise PolicyResolutionError("Requested skill is not allowed for this assistant")


def _select_unspecified(
    requested: str | DefinitionRef | None,
    profile: AssistantProfileSpec | None,
) -> tuple[SkillSpec | None, str]:
    if requested == "none":
        if profile is not None and not profile.selection.allow_no_skill:
            raise PolicyResolutionError("This profile requires a skill")
        return None, "none"
    if requested == "auto":
        if profile is not None and profile.selection.mode == "none":
            raise PolicyResolutionError("This profile does not select skills")
        return None, "auto"
    if profile is None:
        return None, "none"
    if profile.selection.mode == "auto":
        return None, "auto"
    if profile.selection.mode == "manual":
        return None, "manual"
    if profile.selection.allow_no_skill:
        return None, "none"
    raise PolicyResolutionError("This profile requires a skill")


def _normalize_skill_request(
    skill: str | DefinitionRef | None,
) -> str | DefinitionRef | None:
    if skill is None or isinstance(skill, DefinitionRef):
        return skill
    text = str(skill).strip()
    if text in {"", "auto", "none"}:
        return None if text == "" else text
    if "@" in text:
        return _parse_versioned_ref(text)
    return text


def _matches_skill(candidate: SkillSpec, requested: str | DefinitionRef) -> bool:
    if isinstance(requested, DefinitionRef):
        return candidate.ref == requested
    return candidate.slug == requested


def _as_ref(
    value: str | DefinitionRef,
    registry: DefinitionRegistry,
    kind: str,
    scope: DefinitionScope,
) -> DefinitionRef:
    if isinstance(value, DefinitionRef):
        return value
    text = str(value).strip()
    if "@" in text:
        return _parse_versioned_ref(text)
    return registry.resolve_latest(kind, text, scope=scope)


def _parse_versioned_ref(text: str) -> DefinitionRef:
    slug, _, version = text.partition("@")
    try:
        parsed = int(version)
    except ValueError as exc:
        raise DefinitionValidationError(
            f"Invalid definition reference {text!r}"
        ) from exc
    if not slug or parsed < 1:
        raise DefinitionValidationError(f"Invalid definition reference {text!r}")
    return DefinitionRef(slug, parsed)


def _digest(payload: dict[str, Any] | None) -> str | None:
    if payload is None:
        return None
    return content_digest(payload)


def _intersect_providers(
    app_allowed: Iterable[str] | None,
    profile_allowed: tuple[str, ...] | None,
) -> frozenset[str] | None:
    try:
        resolved = resolve_allowed_providers(
            None if app_allowed is None else list(app_allowed)
        )
    except NoTokenError as exc:
        raise PolicyResolutionError(str(exc)) from exc
    if resolved is not None and not resolved:
        raise PolicyResolutionError("No provider is allowed by the current policy")
    if profile_allowed is None:
        return None if resolved is None else frozenset(resolved)
    profile_set = set(profile_allowed)
    if resolved is None:
        allowed = profile_set
    else:
        allowed = resolved & profile_set
    if not allowed:
        raise PolicyResolutionError("No provider is allowed by the current policy")
    return frozenset(allowed)


def _base_tools(
    app_allowed: Iterable[str] | None,
    profile_tools: tuple[str, ...] | None,
) -> frozenset[str] | None:
    if app_allowed is None and profile_tools is None:
        return None
    if app_allowed is None:
        return frozenset(profile_tools or ())
    app_set = {str(item) for item in app_allowed}
    if profile_tools is None:
        return frozenset(app_set)
    return frozenset(app_set & set(profile_tools))


def _skill_tools_available(
    skill: SkillSpec,
    authorized: frozenset[str] | None,
    registered: set[str] | None,
) -> bool:
    needed = set(skill.required_tools)
    if authorized is not None and not needed <= authorized:
        return False
    if registered is not None and not needed <= registered:
        return False
    return True


def _intersect_tools(
    app_allowed: Iterable[str] | None,
    profile_tools: tuple[str, ...] | None,
    skill: SkillSpec | None,
) -> frozenset[str] | None:
    base = _base_tools(app_allowed, profile_tools)
    if skill is None:
        return base
    skill_tools = set(skill.required_tools) | set(skill.optional_tools)
    if base is None:
        return frozenset(skill_tools)
    return frozenset(base & skill_tools)


def _strictest_int(left: int | None, right: int | None) -> int | None:
    values = [item for item in (left, right) if item is not None]
    return min(values) if values else None


def _strictest_float(left: float | None, right: float | None) -> float | None:
    values = [item for item in (left, right) if item is not None]
    return min(values) if values else None
