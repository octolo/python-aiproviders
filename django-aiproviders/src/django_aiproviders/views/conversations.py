"""Conversation API: durable messages, not Handle history."""

from __future__ import annotations

from typing import Any

from aiproviders.memory import ConversationAccessError
from aiproviders.summarization import ContextOverflowError
from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_http_methods

from django_aiproviders.scope import scope_for_request, user_has_conversation_access
from django_aiproviders.services.conversation import (
    ConversationConflict,
    ConversationService,
)
from django_aiproviders.views.prompt import (
    MAX_BODY_BYTES,
    MAX_QUERY_CHARS,
    PromptRequestError,
    _error_response,
    _parse_context,
    _parse_first,
    _parse_json_body,
    _require_str,
)


def _json_body(request: HttpRequest) -> dict[str, Any]:
    content_type = (request.content_type or "").split(";")[0].strip().lower()
    if content_type == "application/json":
        return _parse_json_body(request)
    if len(request.body) > MAX_BODY_BYTES:
        raise PromptRequestError("Request body is too large.")
    return request.POST.dict()


def _conversation_payload(conversation) -> dict[str, Any]:
    return {
        "id": str(conversation.id),
        "title": conversation.title,
        "status": conversation.status,
        "version": conversation.version,
        "updated_at": conversation.updated_at.isoformat(),
    }


def _service() -> ConversationService:
    return ConversationService()


def _require_conversation_user(request: HttpRequest) -> JsonResponse | None:
    if user_has_conversation_access(request.user):
        return None
    return JsonResponse({"error": "Conversation access denied."}, status=403)


MAX_PAGE_SIZE = 200
DEFAULT_PAGE_SIZE = 50


@staff_member_required
@require_http_methods(["GET", "POST"])
def conversation_list(request: HttpRequest) -> JsonResponse:
    denied = _require_conversation_user(request)
    if denied is not None:
        return denied
    scope = scope_for_request(request)
    service = _service()
    try:
        if request.method == "GET":
            items = [_conversation_payload(item) for item in service.list(scope)]
            return JsonResponse({"conversations": items, "count": len(items)})
        data = _json_body(request)
        title = _require_str(data.get("title"), "title", max_chars=255)
        conversation = service.create(scope, title=title)
        return JsonResponse(_conversation_payload(conversation), status=201)
    except PromptRequestError as exc:
        return _error_response(exc)
    except ConversationAccessError as exc:
        return JsonResponse({"error": str(exc)}, status=403)


@staff_member_required
@require_http_methods(["GET", "PATCH", "DELETE"])
def conversation_detail(request: HttpRequest, conversation_id: str) -> JsonResponse:
    denied = _require_conversation_user(request)
    if denied is not None:
        return denied
    scope = scope_for_request(request)
    service = _service()
    try:
        if request.method == "GET":
            conversation = service.get(conversation_id, scope)
            return JsonResponse(_conversation_payload(conversation))
        if request.method == "DELETE":
            service.delete(conversation_id, scope)
            return JsonResponse({"deleted": True})
        data = _json_body(request)
        if data.get("status") == "archived":
            conversation = service.archive(conversation_id, scope)
        else:
            title = _require_str(data.get("title"), "title", max_chars=255)
            conversation = service.rename(conversation_id, scope, title=title)
        return JsonResponse(_conversation_payload(conversation))
    except PromptRequestError as exc:
        return _error_response(exc)
    except ConversationAccessError:
        return JsonResponse({"error": "Conversation not found."}, status=404)


@staff_member_required
@require_http_methods(["GET", "POST"])
def conversation_messages(request: HttpRequest, conversation_id: str) -> JsonResponse:
    denied = _require_conversation_user(request)
    if denied is not None:
        return denied
    scope = scope_for_request(request)
    service = _service()
    try:
        if request.method == "GET":
            after_raw = request.GET.get("after_seq")
            through_raw = request.GET.get("through_seq")
            limit_raw = request.GET.get("limit")
            after_seq = int(after_raw) if after_raw not in (None, "") else None
            through_seq = int(through_raw) if through_raw not in (None, "") else None
            limit = (
                min(MAX_PAGE_SIZE, max(1, int(limit_raw)))
                if limit_raw not in (None, "")
                else DEFAULT_PAGE_SIZE
            )
            messages = service.messages(
                conversation_id,
                scope,
                after_seq=after_seq,
                through_seq=through_seq,
                limit=limit,
            )
            items = messages or []
            next_after = items[-1]["sequence"] if items else after_seq
            return JsonResponse(
                {
                    "messages": items,
                    "count": len(items),
                    "next_after_seq": next_after,
                    "limit": limit,
                }
            )
        data = _json_body(request)
        content = _require_str(
            data.get("content") or data.get("q"),
            "content",
            max_chars=MAX_QUERY_CHARS,
            allow_empty=False,
        )
        request_id = _require_str(data.get("request_id"), "request_id", max_chars=80)
        backend_raw = data.get("bck") or data.get("backend")
        backend = (
            _require_str(backend_raw, "bck", max_chars=100) or None
            if backend_raw not in (None, "")
            else None
        )
        compare = _parse_first(data.get("compare"))
        first = True if "first" not in data else _parse_first(data.get("first"))
        result = service.send_message(
            conversation_id,
            scope,
            content=content,
            request_id=request_id,
            backend=backend,
            first=first,
            compare=compare,
            context=_parse_context(data.get("context")),
        )
        status = 200 if not result.get("error") else 502
        return JsonResponse(result, status=status)
    except PromptRequestError as exc:
        return _error_response(exc)
    except ConversationConflict as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    except ContextOverflowError as exc:
        return JsonResponse({"error": str(exc)}, status=413)
    except ConversationAccessError as exc:
        message = str(exc)
        if "quota" in message.lower():
            return JsonResponse({"error": message}, status=403)
        return JsonResponse({"error": "Conversation not found."}, status=404)
    except (TypeError, ValueError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)


@staff_member_required
@require_http_methods(["GET"])
def run_detail(request: HttpRequest, run_id: str) -> JsonResponse:
    from django_aiproviders.models import Handle

    denied = _require_conversation_user(request)
    if denied is not None:
        return denied
    scope = scope_for_request(request)
    handle = (
        Handle.objects.filter(run_id=run_id).select_related("conversation_ref").first()
    )
    if (
        handle is None
        or handle.conversation_ref is None
        or handle.conversation_ref.owner_id != scope.owner_id
        or str(handle.conversation_ref.scope or "") != scope.scope
    ):
        return JsonResponse({"error": "Run not found."}, status=404)
    response = handle.response if isinstance(handle.response, dict) else {}
    return JsonResponse(
        {
            "run_id": handle.run_id,
            "request_id": handle.request_id,
            "status": handle.status,
            "conversation_id": str(handle.conversation_ref_id),
            "content": response.get("content") or "",
            "error": (handle.error or {}).get("message") or response.get("error"),
            "usage": {
                "input_tokens": handle.input_tokens,
                "output_tokens": handle.output_tokens,
                "total_tokens": handle.total_tokens,
            },
            "steps": [
                {
                    "order": step.order,
                    "type": step.event_type,
                    "intent": step.intent,
                    "provider": step.provider,
                    "model": step.model_name,
                    "status": step.status,
                    "attempt": step.attempt,
                }
                for step in handle.steps.all()
            ],
        }
    )


@staff_member_required
@require_http_methods(["GET"])
def conversation_export(request: HttpRequest, conversation_id: str) -> JsonResponse:
    denied = _require_conversation_user(request)
    if denied is not None:
        return denied
    scope = scope_for_request(request)
    service = _service()
    try:
        conversation = service.get(conversation_id, scope)
        messages = service.messages(conversation_id, scope)
        summary = service.store.latest_summary(conversation_id, scope=scope)
    except ConversationAccessError:
        return JsonResponse({"error": "Conversation not found."}, status=404)
    return JsonResponse(
        {
            "conversation": _conversation_payload(conversation),
            "messages": messages,
            "summary": summary,
        }
    )
