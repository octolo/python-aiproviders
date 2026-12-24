"""Admin for conversations and messages."""

from django.contrib import admin

from django_aiproviders.models import Conversation, ConversationSummary, Message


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
        "updated_at",
        "token_total",
        "known_cost",
    ]
    list_filter = ["status", "updated_at"]
    search_fields = ["title", "owner__username"]
    readonly_fields = ["id", "version", "created_at", "updated_at"]
    inlines = [MessageInline]

    def token_total(self, obj):
        return sum(handle.total_tokens for handle in obj.handles.all())

    def known_cost(self, obj):
        costs = []
        for summary in obj.summaries.all():
            usage = summary.usage or {}
            if usage.get("total_cost") is None:
                return "unknown"
            costs.append(float(usage["total_cost"]))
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
