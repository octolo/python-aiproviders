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
