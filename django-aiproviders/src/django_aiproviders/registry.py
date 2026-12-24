"""Django-backed definition registry implementing the Python contract."""

from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
from typing import Any

from aiproviders.definitions.canonical import content_digest
from aiproviders.definitions.contracts import (
    AssistantProfileSpec,
    DefinitionRef,
    DefinitionScope,
    RoleSpec,
    SkillSpec,
)
from aiproviders.definitions.exceptions import (
    DefinitionAccessError,
    DefinitionNotFoundError,
    DefinitionUnavailableError,
    DefinitionValidationError,
)
from aiproviders.definitions.limits import BUILTIN_NAMESPACE
from aiproviders.definitions.validation import parse_profile, parse_role, parse_skill

from django_aiproviders.models import (
    AssistantProfile,
    DefinitionStatus,
    Role,
    Skill,
)

_PUBLIC_UNAVAILABLE = "Definition is not available in this scope"
_CACHE: dict[tuple[str, str, str, int], tuple[str, dict[str, Any]]] = {}


def invalidate_definition_cache() -> None:
    _CACHE.clear()


class DjangoRegistry:
    """Read published definitions from the Django ORM."""

    def __init__(
        self, *, namespace: str = "default", include_builtin: bool = True
    ) -> None:
        self.namespace = namespace
        self.include_builtin = include_builtin

    def get_role(
        self, ref: DefinitionRef, *, scope: DefinitionScope | None = None
    ) -> RoleSpec:
        return parse_role(self._canonical("role", ref, scope))

    def get_skill(
        self, ref: DefinitionRef, *, scope: DefinitionScope | None = None
    ) -> SkillSpec:
        return parse_skill(self._canonical("skill", ref, scope))

    def get_profile(
        self, ref: DefinitionRef, *, scope: DefinitionScope | None = None
    ) -> AssistantProfileSpec:
        return parse_profile(self._canonical("profile", ref, scope))

    def resolve_latest(
        self,
        kind: str,
        slug: str,
        *,
        scope: DefinitionScope | None = None,
    ) -> DefinitionRef:
        resolved = self._scope(scope)
        for namespace in _namespaces(resolved):
            versions = list(
                _model_for(kind)
                .objects.filter(
                    namespace=namespace,
                    slug=slug,
                    status=DefinitionStatus.PUBLISHED,
                    is_active=True,
                )
                .values_list("version", flat=True)
            )
            if versions:
                return DefinitionRef(slug, max(versions))
            if _model_for(kind).objects.filter(namespace=namespace, slug=slug).exists():
                raise DefinitionUnavailableError(_PUBLIC_UNAVAILABLE)
        if _model_for(kind).objects.filter(slug=slug).exists():
            raise DefinitionAccessError(_PUBLIC_UNAVAILABLE)
        raise DefinitionNotFoundError(_PUBLIC_UNAVAILABLE)

    def list_roles(
        self, *, scope: DefinitionScope | None = None
    ) -> Sequence[DefinitionRef]:
        return self._list("role", scope)

    def list_skills(
        self,
        *,
        role: DefinitionRef | None = None,
        scope: DefinitionScope | None = None,
    ) -> Sequence[DefinitionRef]:
        refs = self._list("skill", scope)
        if role is None:
            return refs
        allowed = {
            (item.slug, item.version)
            for item in self.get_role(role, scope=scope).allowed_skills
        }
        return [item for item in refs if (item.slug, item.version) in allowed]

    def list_profiles(
        self, *, scope: DefinitionScope | None = None
    ) -> Sequence[DefinitionRef]:
        return self._list("profile", scope)

    def _canonical(
        self,
        kind: str,
        ref: DefinitionRef,
        scope: DefinitionScope | None,
    ) -> dict[str, Any]:
        resolved = self._scope(scope)
        cache_key = (resolved.namespace, kind, ref.slug, ref.version)
        row = self._lookup(kind, ref, resolved)
        cached = _CACHE.get(cache_key)
        if cached is not None and cached[0] == row.digest:
            return deepcopy(cached[1])
        payload = dict(row.canonical)
        if row.digest != content_digest(payload):
            raise DefinitionValidationError(
                "Stored digest does not match canonical content"
            )
        _CACHE[cache_key] = (row.digest, deepcopy(payload))
        return deepcopy(payload)

    def _lookup(
        self, kind: str, ref: DefinitionRef, scope: DefinitionScope
    ) -> Role | Skill | AssistantProfile:
        model = _model_for(kind)
        for namespace in _namespaces(scope):
            row = model.objects.filter(
                namespace=namespace, slug=ref.slug, version=ref.version
            ).first()
            if row is None:
                continue
            if row.status != DefinitionStatus.PUBLISHED or not row.is_active:
                raise DefinitionUnavailableError(_PUBLIC_UNAVAILABLE)
            return row
        if model.objects.filter(slug=ref.slug, version=ref.version).exists():
            raise DefinitionAccessError(_PUBLIC_UNAVAILABLE)
        raise DefinitionNotFoundError(_PUBLIC_UNAVAILABLE)

    def _list(self, kind: str, scope: DefinitionScope | None) -> list[DefinitionRef]:
        resolved = self._scope(scope)
        chosen: dict[tuple[str, int], DefinitionRef] = {}
        for namespace in reversed(_namespaces(resolved)):
            for row in _model_for(kind).objects.filter(
                namespace=namespace,
                status=DefinitionStatus.PUBLISHED,
                is_active=True,
            ):
                chosen[(row.slug, row.version)] = DefinitionRef(row.slug, row.version)
        return sorted(chosen.values(), key=lambda item: (item.slug, item.version))

    def _scope(self, scope: DefinitionScope | None) -> DefinitionScope:
        if scope is not None:
            return scope
        return DefinitionScope(
            namespace=self.namespace, include_builtin=self.include_builtin
        )


def _namespaces(scope: DefinitionScope) -> tuple[str, ...]:
    namespaces = [scope.namespace]
    if scope.include_builtin and scope.namespace != BUILTIN_NAMESPACE:
        namespaces.append(BUILTIN_NAMESPACE)
    return tuple(namespaces)


def _model_for(kind: str) -> type[Role] | type[Skill] | type[AssistantProfile]:
    if kind == "role":
        return Role
    if kind == "skill":
        return Skill
    if kind == "profile":
        return AssistantProfile
    raise DefinitionNotFoundError(_PUBLIC_UNAVAILABLE)
