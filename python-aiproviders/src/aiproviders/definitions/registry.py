"""In-memory definition registry with immutable snapshots."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Protocol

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
    DefinitionConflictError,
    DefinitionNotFoundError,
    DefinitionUnavailableError,
    DefinitionValidationError,
)
from aiproviders.definitions.limits import BUILTIN_NAMESPACE, DEFAULT_NAMESPACE
from aiproviders.definitions.validation import (
    parse_bundle,
    parse_profile,
    parse_role,
    parse_skill,
    profile_to_dict,
    role_to_dict,
    skill_to_dict,
)

_PUBLIC_UNAVAILABLE = "Definition is not available in this scope"


@dataclass(frozen=True)
class DefinitionRecord:
    kind: str
    namespace: str
    slug: str
    version: int
    digest: str
    status: str
    is_active: bool
    source: str
    spec: RoleSpec | SkillSpec | AssistantProfileSpec

    @property
    def ref(self) -> DefinitionRef:
        return DefinitionRef(self.slug, self.version)


class DefinitionRegistry(Protocol):
    def get_role(
        self, ref: DefinitionRef, *, scope: DefinitionScope | None = None
    ) -> RoleSpec: ...

    def get_skill(
        self, ref: DefinitionRef, *, scope: DefinitionScope | None = None
    ) -> SkillSpec: ...

    def get_profile(
        self, ref: DefinitionRef, *, scope: DefinitionScope | None = None
    ) -> AssistantProfileSpec: ...

    def list_roles(
        self, *, scope: DefinitionScope | None = None
    ) -> Sequence[DefinitionRef]: ...

    def list_skills(
        self, *, role: DefinitionRef | None = None, scope: DefinitionScope | None = None
    ) -> Sequence[DefinitionRef]: ...

    def list_profiles(
        self, *, scope: DefinitionScope | None = None
    ) -> Sequence[DefinitionRef]: ...

    def resolve_latest(
        self,
        kind: str,
        slug: str,
        *,
        scope: DefinitionScope | None = None,
    ) -> DefinitionRef: ...


class InMemoryRegistry:
    """Read and publish definitions held in process memory."""

    def __init__(self) -> None:
        self._records: dict[tuple[str, str, str, int], DefinitionRecord] = {}

    def publish_role(
        self,
        document: Mapping[str, Any] | RoleSpec,
        *,
        namespace: str = DEFAULT_NAMESPACE,
        status: str = "published",
        is_active: bool = True,
        source: str = "memory",
    ) -> DefinitionRecord:
        spec = document if isinstance(document, RoleSpec) else parse_role(document)
        return self._store(
            "role", namespace, spec, role_to_dict(spec), status, is_active, source
        )

    def publish_skill(
        self,
        document: Mapping[str, Any] | SkillSpec,
        *,
        namespace: str = DEFAULT_NAMESPACE,
        status: str = "published",
        is_active: bool = True,
        source: str = "memory",
    ) -> DefinitionRecord:
        spec = document if isinstance(document, SkillSpec) else parse_skill(document)
        return self._store(
            "skill", namespace, spec, skill_to_dict(spec), status, is_active, source
        )

    def publish_profile(
        self,
        document: Mapping[str, Any] | AssistantProfileSpec,
        *,
        namespace: str = DEFAULT_NAMESPACE,
        status: str = "published",
        is_active: bool = True,
        source: str = "memory",
    ) -> DefinitionRecord:
        spec = (
            document
            if isinstance(document, AssistantProfileSpec)
            else parse_profile(document)
        )
        return self._store(
            "profile", namespace, spec, profile_to_dict(spec), status, is_active, source
        )

    def publish_bundle(
        self,
        document: Mapping[str, Any],
        *,
        namespace: str = DEFAULT_NAMESPACE,
        source: str = "memory",
    ) -> None:
        bundle = parse_bundle(document)
        for item in bundle["skills"]:
            self.publish_skill(item, namespace=namespace, source=source)
        for item in bundle["roles"]:
            self.publish_role(item, namespace=namespace, source=source)
        for item in bundle["profiles"]:
            self.publish_profile(item, namespace=namespace, source=source)
        self.validate_references(namespace=namespace)

    def deactivate(
        self,
        kind: str,
        ref: DefinitionRef,
        *,
        namespace: str = DEFAULT_NAMESPACE,
    ) -> None:
        key = (namespace, kind, ref.slug, ref.version)
        record = self._records.get(key)
        if record is None:
            raise DefinitionNotFoundError(_PUBLIC_UNAVAILABLE)
        self._records[key] = replace(record, is_active=False, status="retired")

    def validate_references(self, *, namespace: str | None = None) -> None:
        records = [
            record
            for record in self._records.values()
            if namespace is None or record.namespace == namespace
        ]
        for record in records:
            if record.kind == "role":
                self._check_role_refs(record)
            elif record.kind == "profile":
                self._check_profile_refs(record)

    def get_role(
        self, ref: DefinitionRef, *, scope: DefinitionScope | None = None
    ) -> RoleSpec:
        spec = self._get("role", ref, scope).spec
        if not isinstance(spec, RoleSpec):
            raise DefinitionValidationError("Stored role is invalid")
        return spec

    def get_skill(
        self, ref: DefinitionRef, *, scope: DefinitionScope | None = None
    ) -> SkillSpec:
        spec = self._get("skill", ref, scope).spec
        if not isinstance(spec, SkillSpec):
            raise DefinitionValidationError("Stored skill is invalid")
        return spec

    def get_profile(
        self, ref: DefinitionRef, *, scope: DefinitionScope | None = None
    ) -> AssistantProfileSpec:
        spec = self._get("profile", ref, scope).spec
        if not isinstance(spec, AssistantProfileSpec):
            raise DefinitionValidationError("Stored profile is invalid")
        return spec

    def get_record(
        self,
        kind: str,
        ref: DefinitionRef,
        *,
        scope: DefinitionScope | None = None,
    ) -> DefinitionRecord:
        return self._get(kind, ref, scope)

    def resolve_latest(
        self,
        kind: str,
        slug: str,
        *,
        scope: DefinitionScope | None = None,
    ) -> DefinitionRef:
        resolved_scope = scope or DefinitionScope()
        for namespace in _lookup_namespaces(resolved_scope):
            matches = [
                record
                for record in self._records.values()
                if record.kind == kind
                and record.namespace == namespace
                and record.slug == slug
            ]
            visible = [
                record
                for record in matches
                if record.status == "published" and record.is_active
            ]
            if visible:
                chosen = max(visible, key=lambda item: item.version)
                return chosen.ref
            if matches:
                raise DefinitionUnavailableError(_PUBLIC_UNAVAILABLE)
        if any(
            record.kind == kind and record.slug == slug
            for record in self._records.values()
        ):
            raise DefinitionAccessError(_PUBLIC_UNAVAILABLE)
        raise DefinitionNotFoundError(_PUBLIC_UNAVAILABLE)

    def list_roles(
        self, *, scope: DefinitionScope | None = None
    ) -> Sequence[DefinitionRef]:
        return self._list("role", scope)

    def list_skills(
        self, *, role: DefinitionRef | None = None, scope: DefinitionScope | None = None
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

    def snapshot(self) -> dict[tuple[str, str, str, int], DefinitionRecord]:
        return dict(self._records)

    def replace_snapshot(
        self, records: Mapping[tuple[str, str, str, int], DefinitionRecord]
    ) -> None:
        self._records = dict(records)

    def _store(
        self,
        kind: str,
        namespace: str,
        spec: RoleSpec | SkillSpec | AssistantProfileSpec,
        payload: dict[str, Any],
        status: str,
        is_active: bool,
        source: str,
    ) -> DefinitionRecord:
        digest = content_digest(payload)
        key = (namespace, kind, spec.slug, spec.version)
        existing = self._records.get(key)
        if existing is not None:
            if existing.digest == digest:
                return existing
            raise DefinitionConflictError(
                f"{kind} {spec.slug}@{spec.version} already exists with a different digest"
            )
        record = DefinitionRecord(
            kind=kind,
            namespace=namespace,
            slug=spec.slug,
            version=spec.version,
            digest=digest,
            status=status,
            is_active=is_active,
            source=source,
            spec=spec,
        )
        self._records[key] = record
        return record

    def _get(
        self, kind: str, ref: DefinitionRef, scope: DefinitionScope | None
    ) -> DefinitionRecord:
        resolved_scope = scope or DefinitionScope()
        for namespace in _lookup_namespaces(resolved_scope):
            record = self._records.get((namespace, kind, ref.slug, ref.version))
            if record is None:
                continue
            if record.status != "published" or not record.is_active:
                raise DefinitionUnavailableError(_PUBLIC_UNAVAILABLE)
            return record
        if self._exists_elsewhere(kind, ref, resolved_scope):
            raise DefinitionAccessError(_PUBLIC_UNAVAILABLE)
        raise DefinitionNotFoundError(_PUBLIC_UNAVAILABLE)

    def _exists_elsewhere(
        self, kind: str, ref: DefinitionRef, scope: DefinitionScope
    ) -> bool:
        visible = set(_lookup_namespaces(scope))
        return any(
            record.kind == kind
            and record.slug == ref.slug
            and record.version == ref.version
            and record.namespace not in visible
            for record in self._records.values()
        )

    def _list(self, kind: str, scope: DefinitionScope | None) -> list[DefinitionRef]:
        resolved_scope = scope or DefinitionScope()
        chosen: dict[tuple[str, int], DefinitionRef] = {}
        for namespace in reversed(_lookup_namespaces(resolved_scope)):
            for record in self._records.values():
                if (
                    record.kind != kind
                    or record.namespace != namespace
                    or record.status != "published"
                    or not record.is_active
                ):
                    continue
                chosen[(record.slug, record.version)] = record.ref
        return sorted(chosen.values(), key=lambda item: (item.slug, item.version))

    def _check_role_refs(self, record: DefinitionRecord) -> None:
        spec = record.spec
        if not isinstance(spec, RoleSpec):
            return
        scope = DefinitionScope(namespace=record.namespace, include_builtin=True)
        for ref in spec.allowed_skills:
            self.get_skill(ref, scope=scope)

    def _check_profile_refs(self, record: DefinitionRecord) -> None:
        spec = record.spec
        if not isinstance(spec, AssistantProfileSpec):
            return
        scope = DefinitionScope(namespace=record.namespace, include_builtin=True)
        role = self.get_role(spec.role, scope=scope)
        allowed = {(item.slug, item.version) for item in role.allowed_skills}
        for ref in spec.skills:
            skill = self.get_skill(ref, scope=scope)
            if (skill.slug, skill.version) not in allowed:
                raise DefinitionValidationError(
                    f"Profile skill {ref} is not allowed by role {role.ref}"
                )


def _lookup_namespaces(scope: DefinitionScope) -> tuple[str, ...]:
    namespaces = [scope.namespace]
    if scope.include_builtin and scope.namespace != BUILTIN_NAMESPACE:
        namespaces.append(BUILTIN_NAMESPACE)
    return tuple(namespaces)
