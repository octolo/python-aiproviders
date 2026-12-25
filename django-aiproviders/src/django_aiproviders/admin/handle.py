"""Admin for Handle model."""

from django.contrib import admin
from django.utils.translation import gettext_lazy as _

from django_aiproviders.models import Handle, HandleStep
from django_aiproviders.scope import user_has_trace_access


class HandleStepInline(admin.TabularInline):
    model = HandleStep
    extra = 0
    can_delete = False
    readonly_fields = [
        "order",
        "event_type",
        "attempt",
        "intent",
        "provider",
        "model_name",
        "tier",
        "duration_ms",
        "usage",
        "cost",
        "status",
        "error",
        "input_excerpt",
        "output_excerpt",
        "skill_step_id",
    ]


@admin.register(Handle)
class HandleAdmin(admin.ModelAdmin):
    """Admin for Handle traces."""

    inlines = [HandleStepInline]

    list_display = [
        "id",
        "provider",
        "model_name",
        "instruction_short",
        "status",
        "skill_ref",
        "input_tokens",
        "output_tokens",
        "total_tokens_display",
        "known_cost",
        "created_at",
    ]
    list_filter = ["provider", "model_name", "created_at"]
    search_fields = ["instruction", "provider", "model_name"]
    readonly_fields = [
        "created_at",
        "definition_refs",
        "assistant_profile",
        "role",
        "skill",
        "selection_mode",
        "selection_confidence",
    ]
    fieldsets = [
        (
            None,
            {
                "fields": [
                    "provider",
                    "model_name",
                    "instruction",
                ]
            },
        ),
        (
            _("Enhanced"),
            {
                "fields": [
                    "conversation",
                    "conversation_ref",
                    "triggering_message",
                    "run_id",
                    "request_id",
                    "status",
                    "error",
                    "context",
                    "definition_refs",
                    "assistant_profile",
                    "role",
                    "skill",
                    "selection_mode",
                    "selection_confidence",
                ]
            },
        ),
        (_("Tokens"), {"fields": ["input_tokens", "output_tokens"]}),
        (_("Response"), {"fields": ["response"]}),
        (_("Timestamps"), {"fields": ["created_at"]}),
    ]

    def has_module_permission(self, request):
        return user_has_trace_access(request.user)

    def has_view_permission(self, request, obj=None):
        return user_has_trace_access(request.user)

    @admin.display(description=_("Skill"))
    def skill_ref(self, obj):
        refs = obj.definition_refs if isinstance(obj.definition_refs, dict) else {}
        skill = refs.get("skill") if isinstance(refs.get("skill"), dict) else {}
        if not skill:
            return ""
        return f"{skill.get('slug')}@{skill.get('version')}"

    @admin.display(description=_("Instruction"))
    def instruction_short(self, obj):
        """Truncated question for list display."""
        if len(obj.instruction) > 50:
            return obj.instruction[:50] + "..."
        return obj.instruction

    @admin.display(description=_("Total tokens"))
    def total_tokens_display(self, obj):
        """Total tokens for list display."""
        return obj.total_tokens

    @admin.display(description=_("Cost"))
    def known_cost(self, obj):
        usage = {}
        if isinstance(obj.response, dict):
            raw = obj.response.get("raw")
            if isinstance(raw, dict) and isinstance(raw.get("usage"), dict):
                usage = raw["usage"]
        cost = usage.get("total_cost")
        if cost is None:
            return "unknown"
        return cost
