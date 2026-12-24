"""Server-side conversation scope."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.http import HttpRequest


@dataclass(frozen=True)
class ConversationScope:
    owner_id: int | None
    scope: str = ""


def scope_for_request(request: HttpRequest) -> ConversationScope:
    owner_id = (
        request.user.pk if getattr(request.user, "is_authenticated", False) else None
    )
    hook = getattr(settings, "AIPROVIDERS_CONVERSATION_SCOPE", None)
    extra = hook(request) if callable(hook) else ""
    return ConversationScope(owner_id=owner_id, scope=str(extra or ""))


def user_has_conversation_access(user: Any) -> bool:
    if not getattr(user, "is_authenticated", False) or not getattr(
        user, "is_staff", False
    ):
        return False
    permission = getattr(settings, "AIPROVIDERS_CONVERSATION_PERMISSION", "")
    if permission and not user.has_perm(permission):
        return False
    return True


def definition_namespace() -> str:
    return str(
        getattr(settings, "AIPROVIDERS_DEFINITION_NAMESPACE", "default") or "default"
    )


def visible_definition_namespaces() -> list[str]:
    namespace = definition_namespace()
    if namespace == "builtin":
        return ["builtin"]
    return [namespace, "builtin"]


def user_can_view_definitions(user: Any) -> bool:
    if not getattr(user, "is_authenticated", False) or not getattr(
        user, "is_staff", False
    ):
        return False
    return bool(
        user.is_superuser
        or user.has_perm("django_aiproviders.view_definition")
        or user.has_perm("django_aiproviders.change_definition")
        or user.has_perm("django_aiproviders.publish_definition")
    )


def user_can_change_definitions(user: Any) -> bool:
    if not getattr(user, "is_authenticated", False) or not getattr(
        user, "is_staff", False
    ):
        return False
    return bool(
        user.is_superuser or user.has_perm("django_aiproviders.change_definition")
    )


def user_can_use_profile(user: Any) -> bool:
    if not user_has_conversation_access(user):
        return False
    permission = getattr(settings, "AIPROVIDERS_PROFILE_PERMISSION", "")
    if permission and not user.has_perm(permission) and not user.is_superuser:
        return False
    return True


def definition_scope_namespace(conversation_scope: str = "") -> str:
    if conversation_scope:
        return conversation_scope
    return definition_namespace()


def user_can_publish_definitions(user: Any) -> bool:
    if not getattr(user, "is_authenticated", False) or not getattr(
        user, "is_staff", False
    ):
        return False
    return bool(
        user.is_superuser or user.has_perm("django_aiproviders.publish_definition")
    )


def user_has_trace_access(user: Any) -> bool:
    if not getattr(user, "is_authenticated", False) or not getattr(
        user, "is_staff", False
    ):
        return False
    permission = getattr(settings, "AIPROVIDERS_TRACE_PERMISSION", "")
    if permission and not user.has_perm(permission):
        return False
    return True


def scope_matches(conversation: Any, scope: ConversationScope) -> bool:
    if conversation.owner_id is None or scope.owner_id is None:
        return False
    return (
        conversation.owner_id == scope.owner_id
        and str(conversation.scope or "") == scope.scope
    )
