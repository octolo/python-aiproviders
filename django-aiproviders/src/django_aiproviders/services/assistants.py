"""Pin assistant profiles and expose the public catalog for conversations."""

from __future__ import annotations

import json
from typing import Any

from aiproviders.definitions.contracts import DefinitionRef, DefinitionScope
from aiproviders.definitions.exceptions import (
    DefinitionAccessError,
    DefinitionError,
    DefinitionNotFoundError,
    DefinitionUnavailableError,
    DefinitionValidationError,
)
from aiproviders.definitions.limits import BUILTIN_NAMESPACE, MAX_DEFINITION_BYTES
from aiproviders.policy import strictest_limit

from django_aiproviders.models import (
    AssistantProfile,
    Conversation,
    DefinitionStatus,
    Role,
    Skill,
)
from django_aiproviders.registry import DjangoRegistry
from django_aiproviders.scope import definition_scope_namespace

_FORBIDDEN_TURN_KEYS = frozenset(
    {"instructions", "routing", "tools", "role", "assistant_profile", "providers"}
)
_PUBLIC_UNAVAILABLE = "Definition is not available in this scope"


def registry_for(namespace: str) -> DjangoRegistry:
    return DjangoRegistry(namespace=namespace, include_builtin=True)


def scope_for(namespace: str) -> DefinitionScope:
    return DefinitionScope(namespace=namespace, include_builtin=True)


def parse_profile_request(raw: Any) -> tuple[str, int | None]:
    if raw in (None, ""):
        raise DefinitionValidationError("assistant_profile is required")
    if isinstance(raw, str):
        text = raw.strip()
        if "@" in text:
            slug, _, version = text.partition("@")
            return slug, _positive_version(version)
        return text, None
    if isinstance(raw, dict):
        slug = str(raw.get("slug") or "").strip()
        raw_version = raw.get("version")
        if not slug:
            raise DefinitionValidationError("assistant_profile.slug is required")
        if raw_version in (None, ""):
            return slug, None
        return slug, _positive_version(raw_version)
    raise DefinitionValidationError("assistant_profile must be a slug or object")


def pin_profile(
    conversation: Conversation, raw: Any, *, namespace: str
) -> Conversation:
    slug, version = parse_profile_request(raw)
    registry = registry_for(namespace)
    scope = scope_for(namespace)
    ref = (
        DefinitionRef(slug, version)
        if version is not None
        else registry.resolve_latest("profile", slug, scope=scope)
    )
    profile = registry.get_profile(ref, scope=scope)
    role = registry.get_role(profile.role, scope=scope)
    profile_row = _published_row(
        AssistantProfile, namespace, profile.slug, profile.version
    )
    role_row = _published_row(Role, namespace, role.slug, role.version)
    conversation.assistant_profile = profile_row
    conversation.profile_slug = profile.slug
    conversation.profile_version = profile.version
    conversation.profile_digest = profile_row.digest
    conversation.role_slug = role.slug
    conversation.role_version = role.version
    conversation.role_digest = role_row.digest
    policy = dict(conversation.policy or {})
    memory = profile_row.memory if isinstance(profile_row.memory, dict) else {}
    routing = profile_row.routing if isinstance(profile_row.routing, dict) else {}
    if "summarization" in memory:
        policy["summarization"] = bool(memory.get("summarization"))
    if memory.get("summary_threshold") is not None:
        policy["summary_threshold"] = memory.get("summary_threshold")
    if memory.get("min_recent_messages") is not None:
        policy["min_recent_messages"] = memory.get("min_recent_messages")
    if routing.get("allowed_providers") is not None:
        incoming = [str(item) for item in (routing.get("allowed_providers") or [])]
        existing = policy.get("allowed_providers")
        if existing is None:
            policy["allowed_providers"] = incoming
        else:
            allowed = {str(item) for item in existing}
            policy["allowed_providers"] = [name for name in incoming if name in allowed]
    if routing.get("max_tokens") is not None:
        policy["max_tokens"] = strictest_limit(
            policy.get("max_tokens"), routing.get("max_tokens")
        )
    if routing.get("max_cost") is not None:
        policy["max_cost"] = strictest_limit(
            policy.get("max_cost"), routing.get("max_cost")
        )
    if routing.get("max_output_tokens") is not None:
        policy["max_output_tokens"] = strictest_limit(
            policy.get("max_output_tokens"), routing.get("max_output_tokens")
        )
    conversation.policy = policy
    conversation.save(
        update_fields=[
            "assistant_profile",
            "profile_slug",
            "profile_version",
            "profile_digest",
            "role_slug",
            "role_version",
            "role_digest",
            "policy",
            "updated_at",
        ]
    )
    return conversation


def ensure_pinned_profile(conversation: Conversation, *, namespace: str) -> None:
    if not conversation.profile_slug or conversation.profile_version is None:
        return
    registry = registry_for(namespace)
    scope = scope_for(namespace)
    ref = DefinitionRef(conversation.profile_slug, int(conversation.profile_version))
    profile = registry.get_profile(ref, scope=scope)
    row = _published_row(AssistantProfile, namespace, profile.slug, profile.version)
    if conversation.profile_digest and row.digest != conversation.profile_digest:
        raise DefinitionUnavailableError(_PUBLIC_UNAVAILABLE)
    role_ref = DefinitionRef(
        conversation.role_slug, int(conversation.role_version or 0)
    )
    role = registry.get_role(role_ref, scope=scope)
    role_row = _published_row(Role, namespace, role.slug, role.version)
    if conversation.role_digest and role_row.digest != conversation.role_digest:
        raise DefinitionUnavailableError(_PUBLIC_UNAVAILABLE)
    if profile.role != role.ref:
        raise DefinitionUnavailableError(_PUBLIC_UNAVAILABLE)


def public_catalog(namespace: str) -> list[dict[str, Any]]:
    registry = registry_for(namespace)
    scope = scope_for(namespace)
    items: list[dict[str, Any]] = []
    for ref in registry.list_profiles(scope=scope):
        try:
            profile = registry.get_profile(ref, scope=scope)
            role = registry.get_role(profile.role, scope=scope)
            skills = []
            for skill_ref in profile.skills:
                skill = registry.get_skill(skill_ref, scope=scope)
                skills.append(
                    {
                        "slug": skill.slug,
                        "version": skill.version,
                        "name": skill.name,
                        "description": skill.description,
                    }
                )
        except DefinitionError:
            continue
        items.append(
            {
                "slug": profile.slug,
                "version": profile.version,
                "name": profile.name,
                "description": profile.description,
                "role": {
                    "slug": role.slug,
                    "version": role.version,
                    "name": role.name,
                },
                "selection": {
                    "mode": profile.selection.mode,
                    "allow_no_skill": profile.selection.allow_no_skill,
                },
                "skills": skills,
            }
        )
    return items


def pin_skill_ref(
    conversation: Conversation, request_skill: str | None, *, namespace: str
) -> str | None:
    if request_skill in (None, "", "auto", "none"):
        return request_skill or None
    if "@" in request_skill:
        return request_skill
    if not conversation.profile_slug or conversation.profile_version is None:
        return request_skill
    registry = registry_for(namespace)
    scope = scope_for(namespace)
    profile = registry.get_profile(
        DefinitionRef(conversation.profile_slug, int(conversation.profile_version)),
        scope=scope,
    )
    matches = [item for item in profile.skills if item.slug == request_skill]
    if len(matches) == 1:
        return f"{matches[0].slug}@{matches[0].version}"
    return request_skill


def parse_skill_request(raw: Any) -> str | None:
    if raw in (None, ""):
        return None
    if isinstance(raw, dict):
        slug = str(raw.get("slug") or "").strip()
        version = raw.get("version")
        if not slug:
            raise DefinitionValidationError("skill.slug is required")
        if version in (None, ""):
            return slug
        return f"{slug}@{_positive_version(version)}"
    text = str(raw).strip()
    if text in {"auto", "none"}:
        return text
    if "@" in text:
        slug, _, version = text.partition("@")
        return f"{slug}@{_positive_version(version)}"
    if not text:
        return None
    return text


def parse_skill_input(raw: Any) -> dict[str, Any] | None:
    if raw in (None, ""):
        return None
    if not isinstance(raw, dict):
        raise DefinitionValidationError("skill_input must be a JSON object")
    encoded = json.dumps(raw, ensure_ascii=False)
    if len(encoded.encode("utf-8")) > MAX_DEFINITION_BYTES:
        raise DefinitionValidationError("skill_input exceeds the size limit")
    blocked = _FORBIDDEN_TURN_KEYS.intersection(raw)
    if blocked:
        raise DefinitionValidationError("skill_input contains a forbidden field")
    return dict(raw)


def reject_client_policy(
    payload: dict[str, Any], *, allow_profile: bool = False
) -> None:
    blocked = set(_FORBIDDEN_TURN_KEYS.intersection(payload))
    if allow_profile:
        blocked.discard("assistant_profile")
    if blocked:
        raise DefinitionValidationError("The client cannot supply assistant policy")


def conversation_namespace(conversation: Conversation) -> str:
    return definition_scope_namespace(str(conversation.scope or ""))


def definition_refs_payload(
    conversation: Conversation,
    payload: dict[str, Any] | None,
    *,
    request_skill: str | None,
    skill_input: dict[str, Any] | None,
) -> dict[str, Any]:
    data = payload if isinstance(payload, dict) else {}
    return {
        "assistant_profile": data.get("assistant_profile")
        or _conversation_profile_ref(conversation),
        "role": data.get("role") or _conversation_role_ref(conversation),
        "skill": data.get("skill"),
        "skill_selection": data.get("skill_selection"),
        "request_skill": request_skill,
        "skill_input": skill_input or {},
    }


def lookup_definition_rows(refs: dict[str, Any], *, namespace: str) -> dict[str, Any]:
    return {
        "assistant_profile": _row_from_ref(
            AssistantProfile, namespace, refs.get("assistant_profile")
        ),
        "role": _row_from_ref(Role, namespace, refs.get("role")),
        "skill": _row_from_ref(Skill, namespace, refs.get("skill")),
    }


def public_definition_error(exc: DefinitionError) -> str:
    if isinstance(
        exc,
        DefinitionAccessError | DefinitionNotFoundError | DefinitionUnavailableError,
    ):
        return _PUBLIC_UNAVAILABLE
    return str(exc)


def _conversation_profile_ref(conversation: Conversation) -> dict[str, Any] | None:
    if not conversation.profile_slug or conversation.profile_version is None:
        return None
    return {
        "slug": conversation.profile_slug,
        "version": conversation.profile_version,
        "digest": conversation.profile_digest,
    }


def _conversation_role_ref(conversation: Conversation) -> dict[str, Any] | None:
    if not conversation.role_slug or conversation.role_version is None:
        return None
    return {
        "slug": conversation.role_slug,
        "version": conversation.role_version,
        "digest": conversation.role_digest,
    }


def _published_row(
    model: type[AssistantProfile] | type[Role] | type[Skill],
    namespace: str,
    slug: str,
    version: int,
) -> Any:
    row = _lookup_row(model, namespace, slug, version, published_only=True)
    if row is None:
        raise DefinitionUnavailableError(_PUBLIC_UNAVAILABLE)
    return row


def _row_from_ref(
    model: type[AssistantProfile] | type[Role] | type[Skill],
    namespace: str,
    ref: Any,
) -> Any:
    if not isinstance(ref, dict) or not ref.get("slug") or not ref.get("version"):
        return None
    return _lookup_row(
        model,
        namespace,
        str(ref["slug"]),
        int(ref["version"]),
        published_only=False,
    )


def _lookup_row(
    model: type[AssistantProfile] | type[Role] | type[Skill],
    namespace: str,
    slug: str,
    version: int,
    *,
    published_only: bool,
) -> Any:
    namespaces = [namespace]
    if namespace != BUILTIN_NAMESPACE:
        namespaces.append(BUILTIN_NAMESPACE)
    for candidate in namespaces:
        query = model.objects.filter(namespace=candidate, slug=slug, version=version)
        if published_only:
            query = query.filter(status=DefinitionStatus.PUBLISHED, is_active=True)
        row = query.first()
        if row is not None:
            return row
    return None


def _positive_version(value: Any) -> int:
    try:
        version = int(value)
    except (TypeError, ValueError) as exc:
        raise DefinitionValidationError("version must be a positive integer") from exc
    if version < 1:
        raise DefinitionValidationError("version must be a positive integer")
    return version
