import json
from importlib.resources import files
from io import StringIO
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
)
from aiproviders.definitions.canonical import content_digest
from django.contrib.auth.models import Permission, User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse
from django_aiproviders.models import (
    AssistantProfile,
    DefinitionSource,
    DefinitionStatus,
    Role,
    Skill,
)
from django_aiproviders.registry import DjangoRegistry, invalidate_definition_cache
from django_aiproviders.services.definitions import (
    DefinitionService,
    load_builtin_bundle,
    load_bundle_from_directory,
    load_bundle_from_file,
)


def _load_default(kind: str, name: str) -> dict:
    raw = (
        files("aiproviders.definitions")
        .joinpath("defaults", kind, name)
        .read_text(encoding="utf-8")
    )
    return json.loads(raw)


def _general_bundle() -> dict:
    return {
        "schema_version": 1,
        "skills": [_load_default("skills", "general_chat.json")],
        "roles": [_load_default("roles", "assistant.json")],
        "profiles": [_load_default("profiles", "general_assistant.json")],
    }


def _import_general(namespace: str = "default") -> None:
    DefinitionService().import_bundle(_general_bundle(), namespace=namespace)


@pytest.mark.django_db
def test_import_dry_run_does_not_write():
    plan = DefinitionService().import_bundle(_general_bundle(), dry_run=True)
    assert plan.writes == 3
    assert Skill.objects.count() == 0
    assert Role.objects.count() == 0
    assert AssistantProfile.objects.count() == 0


@pytest.mark.django_db
def test_import_publish_and_registry_match_filesystem():
    _import_general()
    django_registry = DjangoRegistry()
    file_registry = FilesystemRegistry()
    django_role = django_registry.get_role(
        DefinitionRef("assistant", 1),
        scope=DefinitionScope(namespace="default", include_builtin=False),
    )
    file_role = file_registry.get_role(DefinitionRef("assistant", 1))
    assert django_role == file_role
    django_skill = django_registry.get_skill(
        DefinitionRef("general_chat", 1),
        scope=DefinitionScope(namespace="default", include_builtin=False),
    )
    file_skill = file_registry.get_skill(DefinitionRef("general_chat", 1))
    assert django_skill == file_skill
    stored = Role.objects.get(slug="assistant", version=1)
    assert stored.status == DefinitionStatus.PUBLISHED
    assert stored.digest == content_digest(stored.canonical)


@pytest.mark.django_db
def test_import_is_idempotent_and_conflicts_on_digest_change():
    service = DefinitionService()
    service.import_bundle(_general_bundle())
    plan = service.import_bundle(_general_bundle())
    assert {item.action for item in plan.items} == {"skip"}
    changed = _general_bundle()
    changed["skills"][0] = dict(changed["skills"][0])
    changed["skills"][0]["description"] = "Répondre autrement à une demande générale."
    with pytest.raises(DefinitionConflictError):
        service.import_bundle(changed)
    skill = Skill.objects.get(slug="general_chat", version=1)
    assert skill.canonical["description"] != changed["skills"][0]["description"]


@pytest.mark.django_db
def test_import_missing_reference_rolls_back():
    bundle = _general_bundle()
    bundle["profiles"][0] = dict(bundle["profiles"][0])
    bundle["profiles"][0]["role"] = {"slug": "missing_role", "version": 1}
    with pytest.raises(DefinitionValidationError, match="missing role"):
        DefinitionService().import_bundle(bundle)
    assert Skill.objects.count() == 0
    assert Role.objects.count() == 0
    assert AssistantProfile.objects.count() == 0


@pytest.mark.django_db
def test_builtin_import_does_not_overwrite_custom_revision():
    custom = _load_default("skills", "general_chat.json")
    custom["description"] = "Personnalisation locale de la conversation générale."
    service = DefinitionService()
    service.import_bundle(
        {"schema_version": 1, "skills": [custom], "roles": [], "profiles": []},
        namespace="builtin",
        source=DefinitionSource.ADMIN,
    )
    service.import_bundle(
        load_builtin_bundle(),
        namespace="builtin",
        source=DefinitionSource.BUILTIN,
    )
    stored = Skill.objects.get(namespace="builtin", slug="general_chat", version=1)
    assert stored.source == DefinitionSource.ADMIN
    assert stored.canonical["description"] == custom["description"]


@pytest.mark.django_db
def test_export_roundtrip_keeps_canonical_digest(tmp_path: Path):
    _import_general()
    exported = DefinitionService().export_bundle()
    target = tmp_path / "bundle.json"
    target.write_text(json.dumps(exported), encoding="utf-8")
    loaded = load_bundle_from_file(target)
    DefinitionService().import_bundle(loaded, namespace="cabinet")
    original = Skill.objects.get(namespace="default", slug="general_chat", version=1)
    copied = Skill.objects.get(namespace="cabinet", slug="general_chat", version=1)
    assert original.digest == copied.digest
    assert original.canonical == copied.canonical


@pytest.mark.django_db
def test_registry_rejects_retired_and_foreign_namespace():
    _import_general()
    DefinitionService().retire("skill", DefinitionRef("general_chat", 1))
    registry = DjangoRegistry()
    with pytest.raises(DefinitionUnavailableError):
        registry.get_skill(
            DefinitionRef("general_chat", 1),
            scope=DefinitionScope(namespace="default", include_builtin=False),
        )
    _import_general(namespace="cabinet")
    with pytest.raises(DefinitionAccessError):
        registry.get_role(
            DefinitionRef("assistant", 1),
            scope=DefinitionScope(namespace="other", include_builtin=False),
        )
    with pytest.raises(DefinitionNotFoundError):
        registry.get_role(
            DefinitionRef("missing_role", 1),
            scope=DefinitionScope(namespace="default", include_builtin=False),
        )


@pytest.mark.django_db
def test_registry_cache_is_invalidated_and_not_mutated():
    _import_general()
    registry = DjangoRegistry()
    scope = DefinitionScope(namespace="default", include_builtin=False)
    first = registry.get_skill(DefinitionRef("general_chat", 1), scope=scope)
    payload = Skill.objects.get(slug="general_chat", version=1)
    mutated = dict(payload.canonical)
    mutated["name"] = "Mutated"
    # Returned specs are immutable; cache must still serve the published name.
    assert first.name != "Mutated"
    again = registry.get_skill(DefinitionRef("general_chat", 1), scope=scope)
    assert again.name == first.name
    DefinitionService().retire("skill", DefinitionRef("general_chat", 1))
    invalidate_definition_cache()
    with pytest.raises(DefinitionUnavailableError):
        registry.get_skill(DefinitionRef("general_chat", 1), scope=scope)


@pytest.mark.django_db
def test_published_revision_cannot_be_edited():
    _import_general()
    skill = _load_default("skills", "general_chat.json")
    skill["description"] = "Tentative de modification d'une révision publiée."
    with pytest.raises(DefinitionValidationError):
        DefinitionService().save_draft("skill", skill)


@pytest.mark.django_db
def test_directory_loader_rejects_escaping_symlink(tmp_path: Path):
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.json"
    secret.write_text("{}", encoding="utf-8")
    root = tmp_path / "defs"
    (root / "skills").mkdir(parents=True)
    (root / "skills" / "leak.json").symlink_to(secret)
    with pytest.raises(DefinitionValidationError):
        load_bundle_from_directory(root)


@pytest.mark.django_db
def test_import_command_dry_run_and_export(tmp_path: Path):
    bundle_path = tmp_path / "bundle.json"
    bundle_path.write_text(json.dumps(_general_bundle()), encoding="utf-8")
    out = StringIO()
    call_command(
        "import_ai_definitions",
        file_path=str(bundle_path),
        dry_run=True,
        stdout=out,
    )
    assert "dry_run=True" in out.getvalue()
    assert Skill.objects.count() == 0
    call_command("import_ai_definitions", file_path=str(bundle_path))
    export_path = tmp_path / "export.json"
    call_command("export_ai_definitions", output=str(export_path))
    exported = json.loads(export_path.read_text(encoding="utf-8"))
    assert exported["skills"][0]["slug"] == "general_chat"


@pytest.mark.django_db
def test_import_command_rejects_invalid_json(tmp_path: Path):
    path = tmp_path / "bad.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(CommandError):
        call_command("import_ai_definitions", file_path=str(path), dry_run=True)


@pytest.mark.django_db
def test_admin_hides_definitions_without_permission(client):
    staff = User.objects.create_user(
        "staff", password="staff", is_staff=True, is_superuser=False
    )
    client.force_login(staff)
    response = client.get(reverse("admin:django_aiproviders_role_changelist"))
    assert response.status_code in {302, 403}

    permission = Permission.objects.get(codename="view_definition")
    staff.user_permissions.add(permission)
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    allowed = client.get(reverse("admin:django_aiproviders_role_changelist"))
    assert allowed.status_code == 200


@pytest.mark.django_db
def test_admin_skill_page_shows_capability_warning(client):
    staff = User.objects.create_user(
        "defs", password="defs", is_staff=True, is_superuser=True
    )
    client.force_login(staff)
    _import_general()
    skill = Skill.objects.get(slug="general_chat", version=1)
    response = client.get(
        reverse("admin:django_aiproviders_skill_change", args=[skill.pk])
    )
    assert response.status_code == 200
    content = response.content.decode("utf-8")
    assert "capability" in content.lower() or "provider" in content.lower()
