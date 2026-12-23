"""Admin for provider model."""

import json
import logging

from django.contrib import admin
from django.urls import reverse
from django_boosted import admin_boost_view
from django_providerkit.admin.provider import BaseProviderAdmin
from virtualqueryset.queryset import VirtualQuerySet

from django_aiproviders.forms.handle import TestForm
from django_aiproviders.models import AIProviderModel
from django_aiproviders.traces import record_handle

logger = logging.getLogger(__name__)

_MODELS_LIST_DISPLAY = ["id", "obj_type", "owner", "created_at", "default"]
_MODELS_EMPTY = [dict.fromkeys(_MODELS_LIST_DISPLAY, "")]
_NORMALIZED_KEY_TO_DISPLAY = {
    "id": "id",
    "object": "obj_type",
    "owner": "owner",
    "created_at": "created_at",
    "default": "default",
    "ID": "id",
    "Object": "obj_type",
    "Owner": "owner",
    "Created At": "created_at",
    "Default": "default",
}


def _normalize_model_item(item):
    """Map providerkit normalized keys to display keys (handles label vs field names)."""
    if isinstance(item, dict):
        base = dict.fromkeys(_MODELS_LIST_DISPLAY, "")
        for k, v in item.items():
            target = _NORMALIZED_KEY_TO_DISPLAY.get(k)
            if target:
                base[target] = "" if v is None else str(v)
        return base
    return dict.fromkeys(_MODELS_LIST_DISPLAY, "")


def _staff_permission(request):
    return bool(getattr(request.user, "is_staff", False))


def _parse_conversation(raw: str) -> list:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return [{"role": "user", "content": raw}]
    return parsed if isinstance(parsed, list) else []


@admin.register(AIProviderModel)
class ProviderAdmin(BaseProviderAdmin):
    """Admin for AI providers."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin_boost_view("list", "Models", requires_object=True)
    def models_view(self, request, obj):
        """Display LLM models from provider.get_models()."""
        provider = getattr(obj, "_provider", None)
        empty = {
            "queryset": VirtualQuerySet(data=_MODELS_EMPTY),
            "list_display": _MODELS_LIST_DISPLAY,
        }
        if not provider or not hasattr(provider, "get_models"):
            return empty
        try:
            provider.call_service("get_models")
            models = provider.get_service_normalize("get_models")
        except Exception:
            logger.exception("Failed to list models for %s", getattr(obj, "name", ""))
            return empty
        if isinstance(models, dict) and "error" in models:
            return empty
        raw = models if isinstance(models, list) else [models]
        data = [_normalize_model_item(m) for m in raw]
        default_model = getattr(provider, "default_model", None)
        if callable(default_model):
            default_model = default_model()
        if default_model:
            for item in data:
                model_id = item.get("id", item.get("name", "")) or ""
                if model_id == str(default_model):
                    item["default"] = "*"
                    break
        return {"queryset": VirtualQuerySet(data=data), "list_display": _MODELS_LIST_DISPLAY}

    @admin_boost_view(
        "adminform",
        "test",
        requires_object=True,
        permission=_staff_permission,
    )
    def model_view(self, request, obj, form=None):
        """Run a prompt against this provider and store a Handle trace."""
        provider = getattr(obj, "_provider", None)
        default_model = getattr(provider, "default_model", "") if provider else ""
        if callable(default_model):
            default_model = default_model()
        initial = {
            "provider": obj.name,
            "model_name": default_model or "",
        }
        if form is None:
            return {"form": TestForm(initial=initial)}
        if not form.is_valid():
            return {"form": form}

        instruction = form.cleaned_data.get("instruction") or ""
        conversation = _parse_conversation(form.cleaned_data.get("conversation") or "")
        context = form.cleaned_data.get("context") or {}
        model_name = form.cleaned_data.get("model_name") or default_model or obj.name
        response: dict = {}
        usage = None
        error = None
        if provider is None:
            error = "Provider is not available"
        else:
            try:
                response = provider.prompt(
                    instruction,
                    conversation=conversation or None,
                    context=context or None,
                )
                if isinstance(response, dict):
                    usage = response.get("usage")
            except Exception as exc:
                logger.exception("Admin prompt failed for %s", obj.name)
                error = str(exc)
                response = {"error": error}

        handle = record_handle(
            instruction=instruction,
            conversation=conversation,
            context=context if isinstance(context, dict) else {},
            provider_name=obj.name,
            model_name=str(model_name),
            usage=usage if isinstance(usage, dict) else None,
            response=response if isinstance(response, dict) else {"result": response},
        )
        if handle is None:
            return {"form": form}
        return {
            "redirect_url": reverse(
                "admin:django_aiproviders_handle_change", args=[handle.pk]
            )
        }
