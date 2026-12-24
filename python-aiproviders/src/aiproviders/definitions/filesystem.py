"""Load role, skill, and profile definitions from package data and directories."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from importlib.resources import files
from pathlib import Path
from typing import Any

from aiproviders.definitions.contracts import (
    AssistantProfileSpec,
    DefinitionRef,
    RoleSpec,
    SkillSpec,
)
from aiproviders.definitions.exceptions import DefinitionValidationError
from aiproviders.definitions.limits import (
    BUILTIN_NAMESPACE,
    DEFAULT_NAMESPACE,
    MAX_BUNDLE_BYTES,
    MAX_DEFINITION_BYTES,
)
from aiproviders.definitions.registry import DefinitionRecord, InMemoryRegistry

_KIND_DIRS = {"roles": "role", "skills": "skill", "profiles": "profile"}


class FilesystemRegistry(InMemoryRegistry):
    """Read-only registry built from builtin resources and configured directories."""

    def __init__(
        self,
        *,
        include_builtin: bool = True,
        directories: Sequence[str | Path] | None = None,
        namespace: str = DEFAULT_NAMESPACE,
    ) -> None:
        super().__init__()
        self.include_builtin = include_builtin
        self.directories = tuple(Path(item) for item in directories or ())
        self.namespace = namespace
        self.reload()

    def reload(self) -> None:
        loaded = InMemoryRegistry()
        if self.include_builtin:
            _load_builtin(loaded)
        for directory in self.directories:
            _load_directory(loaded, directory, default_namespace=self.namespace)
        loaded.validate_references()
        self.replace_snapshot(loaded.snapshot())

    def publish_role(
        self,
        document: Mapping[str, Any] | RoleSpec,
        *,
        namespace: str = DEFAULT_NAMESPACE,
        status: str = "published",
        is_active: bool = True,
        source: str = "memory",
    ) -> DefinitionRecord:
        del document, namespace, status, is_active, source
        raise DefinitionValidationError("FilesystemRegistry is read-only")

    def publish_skill(
        self,
        document: Mapping[str, Any] | SkillSpec,
        *,
        namespace: str = DEFAULT_NAMESPACE,
        status: str = "published",
        is_active: bool = True,
        source: str = "memory",
    ) -> DefinitionRecord:
        del document, namespace, status, is_active, source
        raise DefinitionValidationError("FilesystemRegistry is read-only")

    def publish_profile(
        self,
        document: Mapping[str, Any] | AssistantProfileSpec,
        *,
        namespace: str = DEFAULT_NAMESPACE,
        status: str = "published",
        is_active: bool = True,
        source: str = "memory",
    ) -> DefinitionRecord:
        del document, namespace, status, is_active, source
        raise DefinitionValidationError("FilesystemRegistry is read-only")

    def publish_bundle(
        self,
        document: Mapping[str, Any],
        *,
        namespace: str = DEFAULT_NAMESPACE,
        source: str = "memory",
    ) -> None:
        del document, namespace, source
        raise DefinitionValidationError("FilesystemRegistry is read-only")

    def deactivate(
        self,
        kind: str,
        ref: DefinitionRef,
        *,
        namespace: str = DEFAULT_NAMESPACE,
    ) -> None:
        del kind, ref, namespace
        raise DefinitionValidationError("FilesystemRegistry is read-only")


def _load_builtin(registry: InMemoryRegistry) -> None:
    root = files("aiproviders.definitions").joinpath("defaults")
    for folder, kind in _KIND_DIRS.items():
        directory = root.joinpath(folder)
        if not directory.is_dir():
            continue
        for item in directory.iterdir():
            if item.name.endswith(".json"):
                _publish_document(
                    registry,
                    kind,
                    _read_json_resource(item.read_text(encoding="utf-8"), item.name),
                    namespace=BUILTIN_NAMESPACE,
                    source="builtin",
                )


def _load_directory(
    registry: InMemoryRegistry, directory: Path, *, default_namespace: str
) -> None:
    root = directory.expanduser().resolve()
    if not root.is_dir():
        raise DefinitionValidationError(
            f"Definition directory does not exist: {directory}"
        )
    for path in _iter_json_files(root):
        relative = path.relative_to(root)
        namespace, kind = _classify_path(relative, default_namespace)
        payload = _read_json_file(path, kind == "bundle")
        if kind == "bundle":
            _publish_bundle(registry, payload, namespace=namespace)
            continue
        _publish_document(
            registry, kind, payload, namespace=namespace, source="filesystem"
        )


def _iter_json_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        _reject_escaping_dirs(current, dirnames, root)
        for name in filenames:
            if not name.endswith(".json"):
                continue
            path = current / name
            _assert_safe_file(path, root)
            found.append(path)
    return sorted(found)


def _reject_escaping_dirs(current: Path, dirnames: list[str], root: Path) -> None:
    kept: list[str] = []
    for name in dirnames:
        child = current / name
        resolved = child.resolve()
        if child.is_symlink() and not _is_within(resolved, root):
            raise DefinitionValidationError(
                "Definition symlink escapes the configured root"
            )
        if not _is_within(resolved, root):
            raise DefinitionValidationError(
                "Definition path escapes the configured root"
            )
        kept.append(name)
    dirnames[:] = kept


def _assert_safe_file(path: Path, root: Path) -> None:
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


def _publish_document(
    registry: InMemoryRegistry,
    kind: str,
    payload: dict[str, Any],
    *,
    namespace: str,
    source: str,
) -> None:
    if kind == "role":
        registry.publish_role(payload, namespace=namespace, source=source)
    elif kind == "skill":
        registry.publish_skill(payload, namespace=namespace, source=source)
    elif kind == "profile":
        registry.publish_profile(payload, namespace=namespace, source=source)
    else:
        raise DefinitionValidationError(f"Unknown definition kind {kind!r}")


def _publish_bundle(
    registry: InMemoryRegistry, payload: dict[str, Any], *, namespace: str
) -> None:
    from aiproviders.definitions.validation import parse_bundle

    bundle = parse_bundle(payload)
    for item in bundle["skills"]:
        registry.publish_skill(item, namespace=namespace, source="filesystem")
    for item in bundle["roles"]:
        registry.publish_role(item, namespace=namespace, source="filesystem")
    for item in bundle["profiles"]:
        registry.publish_profile(item, namespace=namespace, source="filesystem")


def _read_json_file(path: Path, is_bundle: bool) -> dict[str, Any]:
    limit = MAX_BUNDLE_BYTES if is_bundle else MAX_DEFINITION_BYTES
    if path.stat().st_size > limit:
        raise DefinitionValidationError(f"{path.name} exceeds {limit} bytes")
    return _read_json_resource(path.read_text(encoding="utf-8"), path.name)


def _read_json_resource(raw: str, name: str) -> dict[str, Any]:
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise DefinitionValidationError(f"{name} is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise DefinitionValidationError(f"{name} must be a JSON object")
    return payload


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True
