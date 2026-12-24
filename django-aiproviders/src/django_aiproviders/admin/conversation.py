"""Admin for conversations and messages."""

from django.contrib import admin
from django.http import HttpRequest

from django_aiproviders.models import Conversation, ConversationSummary, Message


def _owns_conversation(request: HttpRequest, conversation) -> bool:
    if conversation is None:
        return True
    return conversation.owner_id == request.user.pk


def _owner_queryset(request: HttpRequest, queryset, *, owner_field: str):
    if request.user.is_superuser:
        return queryset
    return queryset.filter(**{owner_field: request.user})


class MessageInline(admin.TabularInline):
    model = Message
    extra = 0
    readonly_fields = ["sequence", "role", "content", "status", "created_at"]
    can_delete = False


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "title",
        "owner",
        "status",
        "profile_slug",
        "role_slug",
        "last_skill",
        "updated_at",
        "token_total",
        "known_cost",
    ]
    list_filter = ["status", "updated_at"]
    search_fields = ["title", "owner__username", "profile_slug", "role_slug"]
    readonly_fields = [
        "id",
        "version",
        "assistant_profile",
        "profile_slug",
        "profile_version",
        "profile_digest",
        "role_slug",
        "role_version",
        "role_digest",
        "created_at",
        "updated_at",
    ]
    inlines = [MessageInline]

    def get_queryset(self, request: HttpRequest):
        return _owner_queryset(
            request, super().get_queryset(request), owner_field="owner"
        )

    def has_view_permission(self, request: HttpRequest, obj=None) -> bool:
        if not super().has_view_permission(request, obj):
            return False
        return request.user.is_superuser or _owns_conversation(request, obj)

    def has_change_permission(self, request: HttpRequest, obj=None) -> bool:
        if not super().has_change_permission(request, obj):
            return False
        return request.user.is_superuser or _owns_conversation(request, obj)

    def has_delete_permission(self, request: HttpRequest, obj=None) -> bool:
        if not super().has_delete_permission(request, obj):
            return False
        return request.user.is_superuser or _owns_conversation(request, obj)

    def last_skill(self, obj):
        handle = obj.handles.order_by("-created_at").first()
        if handle is None:
            return ""
        refs = (
            handle.definition_refs if isinstance(handle.definition_refs, dict) else {}
        )
        skill = refs.get("skill") if isinstance(refs.get("skill"), dict) else {}
        if not skill:
            return ""
        return f"{skill.get('slug')}@{skill.get('version')}"

    def token_total(self, obj):
        return sum(handle.total_tokens for handle in obj.handles.all())

    def known_cost(self, obj):
        costs = []
        for summary in obj.summaries.all():
            usage = summary.usage or {}
            if usage.get("total_cost") is None:
                return "unknown"
            costs.append(float(usage["total_cost"]))
        for handle in obj.handles.all():
            usage = {}
            if isinstance(handle.response, dict):
                raw = handle.response.get("raw")
                if isinstance(raw, dict) and isinstance(raw.get("usage"), dict):
                    usage = raw["usage"]
            cost = usage.get("total_cost")
            if cost is None:
                if handle.total_tokens:
                    return "unknown"
                continue
            costs.append(float(cost))
        if not costs:
            return "unknown"
        return sum(costs)


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    list_display = ["conversation", "sequence", "role", "status", "created_at"]
    list_filter = ["role", "status"]
    search_fields = ["content"]
    readonly_fields = [
        "id",
        "conversation",
        "sequence",
        "role",
        "content",
        "created_at",
    ]

    def get_queryset(self, request: HttpRequest):
        return _owner_queryset(
            request,
            super().get_queryset(request),
            owner_field="conversation__owner",
        )

    def has_view_permission(self, request: HttpRequest, obj=None) -> bool:
        if not super().has_view_permission(request, obj):
            return False
        conversation = None if obj is None else obj.conversation
        return request.user.is_superuser or _owns_conversation(request, conversation)


@admin.register(ConversationSummary)
class ConversationSummaryAdmin(admin.ModelAdmin):
    list_display = [
        "conversation",
        "covered_from_seq",
        "covered_through_seq",
        "status",
        "created_at",
    ]
    readonly_fields = [
        "id",
        "conversation",
        "covered_from_seq",
        "covered_through_seq",
        "content",
        "source_version",
        "usage",
        "created_at",
    ]

    def get_queryset(self, request: HttpRequest):
        return _owner_queryset(
            request,
            super().get_queryset(request),
            owner_field="conversation__owner",
        )

    def has_view_permission(self, request: HttpRequest, obj=None) -> bool:
        if not super().has_view_permission(request, obj):
            return False
        conversation = None if obj is None else obj.conversation
        return request.user.is_superuser or _owns_conversation(request, conversation)
