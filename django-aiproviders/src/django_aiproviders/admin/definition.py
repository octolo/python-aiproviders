"""Admin for versioned roles, skills, and assistant profiles."""

from __future__ import annotations

from typing import Any

from aiproviders.definitions.contracts import DefinitionRef
from aiproviders.definitions.exceptions import DefinitionError
from aiproviders.definitions.validation import parse_profile, parse_role, parse_skill
from django.contrib import admin, messages
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect

from django_aiproviders.forms.definition import (
    AssistantProfileAdminForm,
    RoleAdminForm,
    SkillAdminForm,
)
from django_aiproviders.models import (
    AssistantProfile,
    DefinitionStatus,
    ProfileSkill,
    Role,
    RoleSkill,
    Skill,
)
from django_aiproviders.scope import (
    definition_namespace,
    user_can_change_definitions,
    user_can_publish_definitions,
    user_can_view_definitions,
    visible_definition_namespaces,
)
from django_aiproviders.services.definitions import DefinitionService


class RoleSkillInline(admin.TabularInline):
    model = RoleSkill
    extra = 0
    can_delete = False
    readonly_fields = ["skill", "order"]

    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        del request, obj
        return False


class ProfileSkillInline(admin.TabularInline):
    model = ProfileSkill
    extra = 0
    can_delete = False
    readonly_fields = ["skill", "order"]

    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        del request, obj
        return False


class DefinitionAdmin(admin.ModelAdmin):
    definition_kind = ""
    list_display = [
        "slug",
        "version",
        "name",
        "domain",
        "status",
        "is_active",
        "source",
        "updated_at",
    ]
    list_filter = ["status", "is_active", "source", "namespace"]
    search_fields = ["slug", "name", "description"]
    readonly_fields = [
        "id",
        "slug",
        "version",
        "name",
        "description",
        "digest",
        "status",
        "is_active",
        "source",
        "prompt_preview",
        "capability_warning",
        "created_at",
        "updated_at",
        "created_by",
        "updated_by",
    ]
    actions = ["publish_selected", "retire_selected", "duplicate_selected"]

    def get_queryset(self, request: HttpRequest):
        queryset = super().get_queryset(request)
        return queryset.filter(namespace__in=visible_definition_namespaces())

    def has_module_permission(self, request: HttpRequest) -> bool:
        return user_can_view_definitions(request.user)

    def has_view_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        del obj
        return user_can_view_definitions(request.user)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return user_can_change_definitions(request.user)

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        del obj
        return user_can_change_definitions(
            request.user
        ) or user_can_publish_definitions(request.user)

    def get_changeform_initial_data(self, request: HttpRequest) -> dict[str, Any]:
        initial = super().get_changeform_initial_data(request)
        initial.setdefault("namespace", definition_namespace())
        return initial

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        if not user_can_change_definitions(request.user):
            return False
        if obj is not None and obj.status != DefinitionStatus.DRAFT:
            return False
        return True

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None):
        fields = list(super().get_readonly_fields(request, obj))
        if obj is not None:
            fields.append("namespace")
        return fields

    def changeform_view(
        self,
        request: HttpRequest,
        object_id: str | None = None,
        form_url: str = "",
        extra_context: dict[str, Any] | None = None,
    ) -> HttpResponse:
        try:
            return super().changeform_view(request, object_id, form_url, extra_context)
        except DefinitionError as exc:
            self.message_user(request, str(exc), messages.ERROR)
            return HttpResponseRedirect(request.path)

    def save_model(
        self, request: HttpRequest, obj: Any, form: Any, change: bool
    ) -> None:
        del obj, change
        namespace = form.cleaned_data.get("namespace") or definition_namespace()
        if namespace not in visible_definition_namespaces():
            namespace = definition_namespace()
        saved = DefinitionService().save_draft(
            self.definition_kind,
            form.cleaned_data["canonical_text"],
            namespace=namespace,
            user=request.user,
        )
        form.instance.pk = saved.pk
        form.instance = saved

    def domain(self, obj: Any) -> str:
        metadata = obj.metadata or {}
        return str(metadata.get("domain") or "")

    def prompt_preview(self, obj: Any) -> str:
        if not obj.canonical:
            return ""
        try:
            return _preview(self.definition_kind, obj.canonical)
        except DefinitionError as exc:
            return str(exc)

    def capability_warning(self, obj: Any) -> str:
        if not obj.canonical:
            return ""
        try:
            return _capability_warning(self.definition_kind, obj.canonical)
        except DefinitionError as exc:
            return str(exc)

    @admin.action(description="Publish selected drafts")
    def publish_selected(self, request: HttpRequest, queryset: Any) -> None:
        if not user_can_publish_definitions(request.user):
            self.message_user(request, "Publishing is not allowed", messages.ERROR)
            return
        service = DefinitionService()
        for obj in queryset:
            try:
                service.publish(
                    self.definition_kind,
                    DefinitionRef(obj.slug, obj.version),
                    namespace=obj.namespace,
                    user=request.user,
                )
            except DefinitionError as exc:
                self.message_user(request, str(exc), messages.ERROR)

    @admin.action(description="Retire selected revisions")
    def retire_selected(self, request: HttpRequest, queryset: Any) -> None:
        if not user_can_publish_definitions(request.user):
            self.message_user(request, "Retirement is not allowed", messages.ERROR)
            return
        service = DefinitionService()
        for obj in queryset:
            try:
                service.retire(
                    self.definition_kind,
                    DefinitionRef(obj.slug, obj.version),
                    namespace=obj.namespace,
                    user=request.user,
                )
            except DefinitionError as exc:
                self.message_user(request, str(exc), messages.ERROR)

    @admin.action(description="Duplicate as next draft version")
    def duplicate_selected(self, request: HttpRequest, queryset: Any) -> None:
        if not user_can_change_definitions(request.user):
            self.message_user(request, "Duplication is not allowed", messages.ERROR)
            return
        service = DefinitionService()
        for obj in queryset:
            try:
                service.duplicate(
                    self.definition_kind,
                    DefinitionRef(obj.slug, obj.version),
                    namespace=obj.namespace,
                    user=request.user,
                )
            except DefinitionError as exc:
                self.message_user(request, str(exc), messages.ERROR)


@admin.register(Role)
class RoleAdmin(DefinitionAdmin):
    definition_kind = "role"
    form = RoleAdminForm
    inlines = [RoleSkillInline]


@admin.register(Skill)
class SkillAdmin(DefinitionAdmin):
    definition_kind = "skill"
    form = SkillAdminForm


@admin.register(AssistantProfile)
class AssistantProfileAdmin(DefinitionAdmin):
    definition_kind = "profile"
    form = AssistantProfileAdminForm
    inlines = [ProfileSkillInline]


def _preview(kind: str, payload: dict[str, Any]) -> str:
    dummy = "Example user request with fictitious data."
    if kind == "role":
        role = parse_role(payload)
        lines = [f"Role: {role.name}", role.description, "Role instructions:"]
        lines.extend(f"- {item}" for item in role.instructions)
        lines.append(f"User: {dummy}")
        return "\n".join(lines)
    if kind == "skill":
        skill = parse_skill(payload)
        lines = [f"Skill: {skill.name}", skill.description, "Skill instructions:"]
        lines.extend(f"- {item}" for item in skill.instructions)
        lines.append(f"User: {dummy}")
        return "\n".join(lines)
    profile = parse_profile(payload)
    return (
        f"Profile: {profile.name}\n"
        f"Role: {profile.role}\n"
        f"Skills: {', '.join(str(item) for item in profile.skills)}\n"
        f"User: {dummy}"
    )


def _capability_warning(kind: str, payload: dict[str, Any]) -> str:
    providers = _checked_providers()
    if providers is None:
        return "Provider capabilities were not checked."
    if not providers:
        return "No configured provider is available for a capability check."
    needed = _required_capabilities(kind, payload)
    if not needed:
        return "This role has no declared model capability requirements."
    missing = [
        label
        for label, action, output_type, requires in needed
        if not _any_provider_covers(providers, action, output_type, requires)
    ]
    if not missing:
        return "Configured providers cover the declared actions and formats."
    return "No configured provider covers: " + ", ".join(missing)


def _checked_providers() -> list[Any] | None:
    try:
        from aiproviders.helpers import get_ai_providers

        discovered = get_ai_providers(format="python")
    except Exception:  # noqa: BLE001
        return None
    if isinstance(discovered, dict):
        items = list(discovered.values())
    elif isinstance(discovered, list):
        items = discovered
    else:
        return None
    ready = []
    for provider in items:
        try:
            if provider.is_config_ready() and provider.are_packages_installed():
                ready.append(provider)
        except Exception:  # noqa: BLE001
            continue
    return ready


def _required_capabilities(
    kind: str, payload: dict[str, Any]
) -> list[tuple[str, str, str, frozenset[str]]]:
    if kind == "role":
        return []
    if kind == "skill":
        skill = parse_skill(payload)
        skill_items: list[tuple[str, str, str, frozenset[str]]] = [
            (action, action, skill.output_type, frozenset())
            for action in skill.allowed_actions
        ]
        for step in skill.steps:
            requires = (
                frozenset({"structured_json"})
                if step.output_type == "json"
                else frozenset()
            )
            skill_items.append(
                (f"{step.id}:{step.action}", step.action, step.output_type, requires)
            )
        return skill_items
    profile = parse_profile(payload)
    route_items: list[tuple[str, str, str, frozenset[str]]] = []
    for name, route in profile.routing.routes.items():
        requires = frozenset(str(item) for item in route.get("requires") or [])
        output_type = "json" if "structured_json" in requires else "text"
        route_items.append((name, name, output_type, requires))
    return route_items


def _any_provider_covers(
    providers: list[Any],
    action: str,
    output_type: str,
    requires: frozenset[str],
) -> bool:
    for provider in providers:
        actions = set(getattr(provider, "available_intents", None) or [])
        formats = set(getattr(provider, "available_formats", None) or [])
        capabilities: frozenset[str] = frozenset()
        checker = getattr(provider, "capabilities", None)
        if callable(checker):
            capabilities = frozenset(checker())
        if (
            actions
            and action not in actions
            and action
            not in {
                "skill_selector",
                "planner",
                "conversation_summary",
            }
        ):
            continue
        if output_type and formats and output_type not in formats:
            continue
        if requires and not requires <= capabilities:
            continue
        return True
    return False
