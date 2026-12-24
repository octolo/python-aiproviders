"""Publish, import, and export role/skill/profile definitions."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aiproviders.definitions.canonical import content_digest
from aiproviders.definitions.contracts import DefinitionRef
from aiproviders.definitions.exceptions import (
    DefinitionConflictError,
    DefinitionValidationError,
)
from aiproviders.definitions.limits import (
    BUILTIN_NAMESPACE,
    DEFAULT_NAMESPACE,
    MAX_BUNDLE_BYTES,
    MAX_DEFINITION_BYTES,
)
from aiproviders.definitions.validation import (
    parse_bundle,
    parse_profile,
    parse_role,
    parse_skill,
    profile_to_dict,
    role_to_dict,
    skill_to_dict,
)
from django.db import transaction

from django_aiproviders.models import (
    AssistantProfile,
    DefinitionStatus,
    ProfileSkill,
    Role,
    RoleSkill,
    Skill,
)
from django_aiproviders.registry import invalidate_definition_cache

_KIND_DIRS = {"roles": "role", "skills": "skill", "profiles": "profile"}
_KIND_KEYS = (("skill", "skills"), ("role", "roles"), ("profile", "profiles"))


@dataclass
class ImportPlanItem:
    kind: str
    slug: str
    version: int
    digest: str
    action: str


@dataclass
class ImportPlan:
    namespace: str
    items: list[ImportPlanItem] = field(default_factory=list)

    @property
    def writes(self) -> int:
        return sum(1 for item in self.items if item.action == "create")

    @property
    def conflicts(self) -> list[ImportPlanItem]:
        return [item for item in self.items if item.action == "conflict"]


class DefinitionService:
    """Single writer for canonical definitions and their relations."""

    def save_draft(
        self,
        kind: str,
        document: Mapping[str, Any],
        *,
        namespace: str = DEFAULT_NAMESPACE,
        source: str = "admin",
        user: Any = None,
    ) -> Role | Skill | AssistantProfile:
        payload, digest = _canonical(kind, document)
        model = _model_for(kind)
        existing = model.objects.filter(
            namespace=namespace, slug=payload["slug"], version=payload["version"]
        ).first()
        _assert_writable(kind, existing, digest)
        row = existing or model(namespace=namespace)
        _assign_common(row, payload, digest, source, user)
        if kind == "profile":
            if not isinstance(row, AssistantProfile):
                raise DefinitionValidationError("Stored profile is invalid")
            role = _lookup_role(namespace, payload["role"])
            if role is None:
                raise DefinitionValidationError(
                    "Definition is not available in this scope"
                )
            row.role = role
        row.status = DefinitionStatus.DRAFT
        row.is_active = True
        row.save()
        if kind in {"role", "profile"}:
            if not isinstance(row, Role | AssistantProfile):
                raise DefinitionValidationError("Stored definition is invalid")
            self._sync_relations(kind, row, payload, namespace)
        invalidate_definition_cache()
        return row

    def publish(
        self,
        kind: str,
        ref: DefinitionRef,
        *,
        namespace: str = DEFAULT_NAMESPACE,
        user: Any = None,
    ) -> Role | Skill | AssistantProfile:
        model = _model_for(kind)
        with transaction.atomic():
            row = (
                model.objects.select_for_update()
                .filter(namespace=namespace, slug=ref.slug, version=ref.version)
                .first()
            )
            if row is None:
                raise DefinitionValidationError(
                    "Definition is not available in this scope"
                )
            if row.status == DefinitionStatus.PUBLISHED and row.is_active:
                return row
            if row.status != DefinitionStatus.DRAFT:
                raise DefinitionValidationError(
                    "Only a draft revision can be published"
                )
            payload, digest = _canonical(kind, row.canonical)
            self._validate_references(kind, payload, namespace)
            if kind != "skill":
                self._sync_relations(kind, row, payload, namespace)
            row.status = DefinitionStatus.PUBLISHED
            row.is_active = True
            row.digest = digest
            row.canonical = payload
            if user is not None:
                row.updated_by = user
            row.save()
        invalidate_definition_cache()
        return row

    def retire(
        self,
        kind: str,
        ref: DefinitionRef,
        *,
        namespace: str = DEFAULT_NAMESPACE,
        user: Any = None,
    ) -> None:
        model = _model_for(kind)
        updated = model.objects.filter(
            namespace=namespace, slug=ref.slug, version=ref.version
        ).update(status=DefinitionStatus.RETIRED, is_active=False, updated_by=user)
        if not updated:
            raise DefinitionValidationError("Definition is not available in this scope")
        invalidate_definition_cache()

    def duplicate(
        self,
        kind: str,
        ref: DefinitionRef,
        *,
        namespace: str = DEFAULT_NAMESPACE,
        user: Any = None,
    ) -> Role | Skill | AssistantProfile:
        model = _model_for(kind)
        row = model.objects.filter(
            namespace=namespace, slug=ref.slug, version=ref.version
        ).first()
        if row is None:
            raise DefinitionValidationError("Definition is not available in this scope")
        payload = dict(row.canonical)
        latest = (
            model.objects.filter(namespace=namespace, slug=ref.slug)
            .order_by("-version")
            .values_list("version", flat=True)
            .first()
            or ref.version
        )
        payload["version"] = int(latest) + 1
        return self.save_draft(
            kind,
            payload,
            namespace=namespace,
            source="admin",
            user=user,
        )

    def plan_import(
        self,
        bundle: Mapping[str, Any],
        *,
        namespace: str = DEFAULT_NAMESPACE,
        source: str = "import",
    ) -> ImportPlan:
        parsed = parse_bundle(dict(bundle))
        plan = ImportPlan(namespace=namespace)
        for kind, key in _KIND_KEYS:
            for document in parsed[key]:
                payload, digest = _canonical(kind, document)
                plan.items.append(
                    self._plan_item(kind, payload, digest, namespace, source)
                )
        self._validate_bundle_references(parsed, namespace, plan)
        return plan

    def import_bundle(
        self,
        bundle: Mapping[str, Any],
        *,
        namespace: str = DEFAULT_NAMESPACE,
        source: str = "import",
        dry_run: bool = False,
        user: Any = None,
    ) -> ImportPlan:
        plan = self.plan_import(bundle, namespace=namespace, source=source)
        if plan.conflicts:
            item = plan.conflicts[0]
            raise DefinitionConflictError(
                f"{item.kind} {item.slug}@{item.version} "
                "already exists with a different digest"
            )
        if dry_run:
            return plan
        parsed = parse_bundle(dict(bundle))
        with transaction.atomic():
            for document in parsed["skills"]:
                self._import_one("skill", document, namespace, source, user)
            for document in parsed["roles"]:
                self._import_one("role", document, namespace, source, user)
            for document in parsed["profiles"]:
                self._import_one("profile", document, namespace, source, user)
        invalidate_definition_cache()
        return plan

    def export_bundle(
        self,
        *,
        namespace: str = DEFAULT_NAMESPACE,
        include_builtin: bool = False,
    ) -> dict[str, Any]:
        namespaces = [namespace]
        if include_builtin and namespace != BUILTIN_NAMESPACE:
            namespaces.append(BUILTIN_NAMESPACE)
        bundle = {
            "schema_version": 1,
            "roles": _export_kind(Role, namespaces),
            "skills": _export_kind(Skill, namespaces),
            "profiles": _export_kind(AssistantProfile, namespaces),
        }
        parse_bundle(bundle)
        return bundle

    def _import_one(
        self,
        kind: str,
        document: Mapping[str, Any],
        namespace: str,
        source: str,
        user: Any,
    ) -> None:
        payload, digest = _canonical(kind, document)
        item = self._plan_item(kind, payload, digest, namespace, source)
        if item.action == "skip":
            return
        if item.action == "conflict":
            raise DefinitionConflictError(
                f"{kind} {payload['slug']}@{payload['version']} "
                "already exists with a different digest"
            )
        row = self.save_draft(
            kind, payload, namespace=namespace, source=source, user=user
        )
        self.publish(
            kind,
            DefinitionRef(row.slug, row.version),
            namespace=namespace,
            user=user,
        )

    def _plan_item(
        self,
        kind: str,
        payload: dict[str, Any],
        digest: str,
        namespace: str,
        source: str,
    ) -> ImportPlanItem:
        model = _model_for(kind)
        existing = model.objects.filter(
            namespace=namespace, slug=payload["slug"], version=payload["version"]
        ).first()
        action = "create"
        if existing is not None:
            action = _existing_import_action(existing, digest, source)
        return ImportPlanItem(
            kind=kind,
            slug=str(payload["slug"]),
            version=int(payload["version"]),
            digest=digest,
            action=action,
        )

    def _validate_bundle_references(
        self,
        parsed: dict[str, list[dict[str, Any]]],
        namespace: str,
        plan: ImportPlan,
    ) -> None:
        skipped = {
            (item.kind, item.slug, item.version)
            for item in plan.items
            if item.action == "skip"
        }
        skills = _available_keys(Skill, "skill", parsed["skills"], namespace, skipped)
        roles = {(item["slug"], item["version"]): item for item in parsed["roles"]}
        published_roles: dict[tuple[str, int], dict[str, Any]] = {
            (row.slug, row.version): dict(row.canonical)
            for row in Role.objects.filter(
                namespace__in=_visible_namespaces(namespace),
                status=DefinitionStatus.PUBLISHED,
                is_active=True,
            )
        }
        published_roles.update(roles)
        for role in parsed["roles"]:
            if ("role", role["slug"], role["version"]) in skipped:
                continue
            for ref in role["allowed_skills"]:
                if (ref["slug"], ref["version"]) not in skills:
                    raise DefinitionValidationError(
                        f"Role {role['slug']} references a missing skill"
                    )
        for profile in parsed["profiles"]:
            if ("profile", profile["slug"], profile["version"]) in skipped:
                continue
            role_key = (profile["role"]["slug"], profile["role"]["version"])
            role_payload = published_roles.get(role_key)
            if role_payload is None:
                raise DefinitionValidationError(
                    f"Profile {profile['slug']} references a missing role"
                )
            allowed = {
                (item["slug"], item["version"])
                for item in role_payload["allowed_skills"]
            }
            for ref in profile["skills"]:
                key = (ref["slug"], ref["version"])
                if key not in skills:
                    raise DefinitionValidationError(
                        f"Profile {profile['slug']} references a missing skill"
                    )
                if key not in allowed:
                    raise DefinitionValidationError(
                        f"Profile skill {ref['slug']} is not allowed by the role"
                    )

    def _validate_references(
        self, kind: str, payload: dict[str, Any], namespace: str
    ) -> None:
        if kind == "role":
            for ref in payload["allowed_skills"]:
                _require_published(Skill, namespace, ref)
        if kind == "profile":
            role = _require_published(Role, namespace, payload["role"])
            allowed = {
                (item.skill.slug, item.skill.version)
                for item in role.role_skills.select_related("skill")
            }
            if not allowed:
                allowed = {
                    (item["slug"], item["version"])
                    for item in role.canonical.get("allowed_skills") or []
                }
            for ref in payload["skills"]:
                _require_published(Skill, namespace, ref)
                if (ref["slug"], ref["version"]) not in allowed:
                    raise DefinitionValidationError(
                        "Profile skill is not allowed by the role"
                    )

    def _sync_relations(
        self,
        kind: str,
        row: Role | AssistantProfile,
        payload: dict[str, Any],
        namespace: str,
    ) -> None:
        if kind == "role":
            RoleSkill.objects.filter(role=row).delete()
            for index, ref in enumerate(payload["allowed_skills"]):
                skill = _lookup_skill(namespace, ref)
                if skill is not None:
                    RoleSkill.objects.create(role=row, skill=skill, order=index)
            return
        ProfileSkill.objects.filter(profile=row).delete()
        for index, ref in enumerate(payload["skills"]):
            skill = _lookup_skill(namespace, ref)
            if skill is not None:
                ProfileSkill.objects.create(profile=row, skill=skill, order=index)


def load_bundle_from_file(path: str | Path) -> dict[str, Any]:
    target = Path(path)
    resolved = _assert_safe_file(target)
    if resolved.stat().st_size > MAX_BUNDLE_BYTES:
        raise DefinitionValidationError("Import file exceeds the size limit")
    try:
        payload = json.loads(resolved.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DefinitionValidationError("Import file is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise DefinitionValidationError("Import file must be a JSON object")
    return payload


def load_bundle_from_directory(
    directory: str | Path, *, namespace: str = DEFAULT_NAMESPACE
) -> dict[str, Any]:
    root = Path(directory).expanduser().resolve()
    if not root.is_dir():
        raise DefinitionValidationError("Import directory does not exist")
    bundle: dict[str, Any] = {
        "schema_version": 1,
        "roles": [],
        "skills": [],
        "profiles": [],
    }
    total_bytes = 0
    for path in _iter_json_files(root):
        relative = path.relative_to(root)
        file_namespace, kind = _classify_path(relative, namespace)
        if file_namespace != namespace:
            raise DefinitionValidationError(
                "Import directory contains another namespace"
            )
        size = path.stat().st_size
        limit = MAX_BUNDLE_BYTES if kind == "bundle" else MAX_DEFINITION_BYTES
        if size > limit:
            raise DefinitionValidationError(f"{path.name} exceeds {limit} bytes")
        total_bytes += size
        if total_bytes > MAX_BUNDLE_BYTES:
            raise DefinitionValidationError("Import directory exceeds the size limit")
        payload = _read_json_object(path)
        if kind == "bundle":
            _merge_bundle(bundle, payload)
            continue
        bundle[f"{kind}s"].append(payload)
    parse_bundle(bundle)
    return bundle


def load_builtin_bundle() -> dict[str, Any]:
    from aiproviders.definitions.filesystem import FilesystemRegistry

    registry = FilesystemRegistry(include_builtin=True)
    bundle: dict[str, Any] = {
        "schema_version": 1,
        "roles": [],
        "skills": [],
        "profiles": [],
    }
    for record in registry.snapshot().values():
        if record.namespace != BUILTIN_NAMESPACE:
            continue
        if record.kind == "role":
            bundle["roles"].append(role_to_dict(record.spec))  # type: ignore[arg-type]
        elif record.kind == "skill":
            bundle["skills"].append(skill_to_dict(record.spec))  # type: ignore[arg-type]
        else:
            bundle["profiles"].append(profile_to_dict(record.spec))  # type: ignore[arg-type]
    return bundle


def _canonical(kind: str, document: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
    if kind == "role":
        payload = role_to_dict(parse_role(document))
    elif kind == "skill":
        payload = skill_to_dict(parse_skill(document))
    elif kind == "profile":
        payload = profile_to_dict(parse_profile(document))
    else:
        raise DefinitionValidationError(f"Unknown definition kind {kind!r}")
    return payload, content_digest(payload)


def _assign_common(
    row: Role | Skill | AssistantProfile,
    payload: dict[str, Any],
    digest: str,
    source: str,
    user: Any,
) -> None:
    row.slug = str(payload["slug"])
    row.version = int(payload["version"])
    row.name = str(payload["name"])
    row.description = str(payload["description"])
    row.schema_version = int(payload["schema_version"])
    row.metadata = dict(payload.get("metadata") or {})
    row.canonical = payload
    row.digest = digest
    row.source = source
    if isinstance(row, Skill):
        row.definition = payload
    if isinstance(row, Role):
        row.instructions = list(payload["instructions"])
    if isinstance(row, AssistantProfile):
        row.selection = dict(payload["selection"])
        row.tools = list(payload.get("tools") or [])
        row.routing = dict(payload.get("routing") or {})
        row.memory = dict(payload.get("memory") or {})
    if user is not None:
        if row.created_by_id is None:
            row.created_by = user
        row.updated_by = user


def _assert_writable(
    kind: str,
    existing: Role | Skill | AssistantProfile | None,
    digest: str,
) -> None:
    if existing is None:
        return
    if existing.status == DefinitionStatus.PUBLISHED:
        raise DefinitionValidationError(
            "Published definitions are immutable; create a new version"
        )
    if existing.status == DefinitionStatus.RETIRED:
        raise DefinitionConflictError(
            f"{kind} {existing.slug}@{existing.version} is retired"
        )
    if (
        existing.digest
        and existing.digest != digest
        and existing.status != (DefinitionStatus.DRAFT)
    ):
        raise DefinitionConflictError(
            f"{kind} {existing.slug}@{existing.version} "
            "already exists with a different digest"
        )


def _existing_import_action(
    existing: Role | Skill | AssistantProfile, digest: str, source: str
) -> str:
    if source == "builtin" and existing.source != "builtin":
        return "skip"
    if existing.digest == digest:
        if existing.status == DefinitionStatus.PUBLISHED and existing.is_active:
            return "skip"
        if existing.status == DefinitionStatus.RETIRED:
            return "skip"
        return "create"
    return "conflict"


def _available_keys(
    model: type[Skill],
    kind: str,
    documents: list[dict[str, Any]],
    namespace: str,
    skipped: set[tuple[str, str, int]],
) -> set[tuple[str, int]]:
    keys = {
        (item["slug"], item["version"])
        for item in documents
        if (kind, item["slug"], item["version"]) not in skipped
    }
    keys.update(_published_keys(model, namespace))
    return keys


def _model_for(kind: str) -> type[Role] | type[Skill] | type[AssistantProfile]:
    if kind == "role":
        return Role
    if kind == "skill":
        return Skill
    if kind == "profile":
        return AssistantProfile
    raise DefinitionValidationError(f"Unknown definition kind {kind!r}")


def _visible_namespaces(namespace: str) -> list[str]:
    if namespace == BUILTIN_NAMESPACE:
        return [BUILTIN_NAMESPACE]
    return [namespace, BUILTIN_NAMESPACE]


def _published_keys(
    model: type[Role] | type[Skill] | type[AssistantProfile], namespace: str
) -> set[tuple[str, int]]:
    return {
        (row.slug, row.version)
        for row in model.objects.filter(
            namespace__in=_visible_namespaces(namespace),
            status=DefinitionStatus.PUBLISHED,
            is_active=True,
        )
    }


def _require_published(
    model: type[Role] | type[Skill], namespace: str, ref: Mapping[str, Any]
) -> Role | Skill:
    row = _lookup(model, namespace, ref, published_only=True)
    if row is None:
        raise DefinitionValidationError("Definition is not available in this scope")
    return row


def _lookup_skill(namespace: str, ref: Mapping[str, Any]) -> Skill | None:
    return _lookup(Skill, namespace, ref, published_only=False)


def _lookup_role(namespace: str, ref: Mapping[str, Any]) -> Role | None:
    return _lookup(Role, namespace, ref, published_only=False)


def _lookup(
    model: type[Role] | type[Skill],
    namespace: str,
    ref: Mapping[str, Any],
    *,
    published_only: bool,
) -> Any:
    for candidate in _visible_namespaces(namespace):
        query = model.objects.filter(
            namespace=candidate, slug=ref["slug"], version=ref["version"]
        )
        if published_only:
            query = query.filter(status=DefinitionStatus.PUBLISHED, is_active=True)
        row = query.first()
        if row is not None:
            return row
    return None


def _export_kind(
    model: type[Role] | type[Skill] | type[AssistantProfile],
    namespaces: list[str],
) -> list[dict[str, Any]]:
    exported: list[dict[str, Any]] = []
    rows = model.objects.filter(
        namespace__in=namespaces,
        status=DefinitionStatus.PUBLISHED,
        is_active=True,
    ).order_by("namespace", "slug", "version")
    for row in rows:
        payload = dict(row.canonical)
        digest = content_digest(payload)
        if row.digest != digest:
            raise DefinitionValidationError(
                "Stored digest does not match canonical content"
            )
        exported.append(payload)
    return exported


def _assert_safe_file(path: Path) -> Path:
    if path.is_symlink():
        resolved = path.resolve()
        if not resolved.is_file():
            raise DefinitionValidationError("Import path is not allowed")
        return resolved
    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        raise DefinitionValidationError("Import path is not a file")
    return resolved


def _iter_json_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        _reject_escaping_dirs(current, dirnames, root)
        for name in filenames:
            if not name.endswith(".json"):
                continue
            path = current / name
            _assert_safe_directory_file(path, root)
            found.append(path)
    return sorted(found)


def _reject_escaping_dirs(current: Path, dirnames: list[str], root: Path) -> None:
    kept: list[str] = []
    for name in dirnames:
        child = current / name
        resolved = child.resolve()
        if not _is_within(resolved, root):
            raise DefinitionValidationError(
                "Definition path escapes the configured root"
            )
        kept.append(name)
    dirnames[:] = kept


def _assert_safe_directory_file(path: Path, root: Path) -> None:
    resolved = path.resolve()
    if path.is_symlink() and not _is_within(resolved, root):
        raise DefinitionValidationError(
            "Definition symlink escapes the configured root"
        )
    if not _is_within(resolved, root):
        raise DefinitionValidationError("Definition path escapes the configured root")


def _classify_path(relative: Path, default_namespace: str) -> tuple[str, str]:
    parts = relative.parts
    if ".." in parts or relative.is_absolute():
        raise DefinitionValidationError("Definition path is not allowed")
    if len(parts) == 2 and parts[0] in _KIND_DIRS:
        return default_namespace, _KIND_DIRS[parts[0]]
    if len(parts) == 3 and parts[1] in _KIND_DIRS:
        return parts[0], _KIND_DIRS[parts[1]]
    if len(parts) == 1 and relative.name == "bundle.json":
        return default_namespace, "bundle"
    if len(parts) == 2 and relative.name == "bundle.json":
        return parts[0], "bundle"
    raise DefinitionValidationError(f"Unsupported definition path: {relative}")


def _merge_bundle(bundle: dict[str, Any], payload: dict[str, Any]) -> None:
    parsed = parse_bundle(payload)
    bundle["roles"].extend(parsed["roles"])
    bundle["skills"].extend(parsed["skills"])
    bundle["profiles"].extend(parsed["profiles"])


def _read_json_object(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DefinitionValidationError(f"{path.name} is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise DefinitionValidationError(f"{path.name} must be a JSON object")
    return payload


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True
