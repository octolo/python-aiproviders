"""Views for prompt (AI provider search)."""

from __future__ import annotations

import json
import logging
from typing import Any

from aiproviders.helpers import prompt as prompt_ai
from django.conf import settings
from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from ..models import AIProviderModel
from ..traces import record_handle, sanitize_context, sanitize_conversation

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 64 * 1024
MAX_QUERY_CHARS = 8000
MAX_BACKEND_CHARS = 100
MAX_CONVERSATION_ITEMS = 100
MAX_CONTEXT_KEYS = 40
_GET_DEPRECATION = (
    "GET no longer runs a prompt. Send a POST request with CSRF to create a run."
)


class PromptRequestError(ValueError):
    """The prompt request body is missing or has an invalid type."""

    def __init__(self, message: str, *, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (dict, list)):
        for key in ("content", "message", "result", "text"):
            if isinstance(value, dict) and key in value:
                nested = _as_text(value[key])
                if nested:
                    return nested
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _find_usage(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    usage = value.get("usage")
    if isinstance(usage, dict):
        return usage
    for key in ("Result", "result", "raw"):
        nested = _find_usage(value.get(key))
        if nested:
            return nested
    return None


def _traced_model_name(provider: Any, traces: list[Any]) -> str:
    for item in reversed(traces):
        if isinstance(item, dict) and item.get("model"):
            return str(item.get("model") or "")
    if provider is None:
        return ""
    return str(
        getattr(provider, "active_model", "")
        or getattr(provider, "default_model", "")
        or ""
    )


def _extract_content_and_usage(response: Any) -> tuple[str, dict[str, Any] | None]:
    """Extract content and usage from provider response (dict or JSON string)."""
    data = response
    if isinstance(response, str):
        try:
            data = json.loads(response)
        except json.JSONDecodeError:
            return response, None
    if not isinstance(data, dict):
        return str(response), None

    usage = _find_usage(data)
    candidates: list[Any] = []
    if isinstance(data.get("Result"), dict):
        candidates.append(data["Result"])
    raw = data.get("raw")
    if isinstance(raw, dict):
        if isinstance(raw.get("result"), dict):
            candidates.append(raw["result"])
        candidates.append(raw)
    if isinstance(data.get("result"), dict):
        candidates.append(data["result"])
    candidates.append(data)

    content = ""
    for candidate in candidates:
        content = _as_text(candidate)
        if content:
            break
    return content, usage


def _error_response(exc: PromptRequestError) -> JsonResponse:
    payload: dict[str, Any] = {"error": str(exc)}
    if exc.field:
        payload["field"] = exc.field
    return JsonResponse(payload, status=400)


def _parse_json_body(request: HttpRequest) -> dict[str, Any]:
    if len(request.body) > MAX_BODY_BYTES:
        raise PromptRequestError("Request body is too large.")
    try:
        data = json.loads(request.body or b"{}")
    except json.JSONDecodeError as exc:
        raise PromptRequestError("Request body must be valid JSON.") from exc
    if not isinstance(data, dict):
        raise PromptRequestError("Request body must be a JSON object.")
    return data


def _require_str(
    value: Any, field: str, *, max_chars: int, allow_empty: bool = True
) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise PromptRequestError(f"{field} must be a string.", field=field)
    text = value.strip()
    if not allow_empty and not text:
        raise PromptRequestError(f"{field} is required.", field=field)
    if len(text) > max_chars:
        raise PromptRequestError(f"{field} is too long.", field=field)
    return text


def _parse_conversation(value: Any) -> list[Any]:
    if value in (None, ""):
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise PromptRequestError(
                "conversation must be a JSON list.", field="conversation"
            ) from exc
    if not isinstance(value, list):
        raise PromptRequestError("conversation must be a list.", field="conversation")
    if len(value) > MAX_CONVERSATION_ITEMS:
        raise PromptRequestError("conversation is too large.", field="conversation")
    return value


def _parse_context(value: Any) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise PromptRequestError(
                "context must be a JSON object.", field="context"
            ) from exc
    if not isinstance(value, dict):
        raise PromptRequestError("context must be an object.", field="context")
    if len(value) > MAX_CONTEXT_KEYS:
        raise PromptRequestError("context has too many fields.", field="context")
    return sanitize_context(value)


def _parse_first(value: Any) -> bool:
    if value in (None, "", False, 0, "0"):
        return False
    if value in (True, 1, "1", "true", "True"):
        return True
    raise PromptRequestError("first must be a boolean.", field="first")


def parse_prompt_post(request: HttpRequest) -> tuple[str, list, str | None, bool, dict]:
    content_type = (request.content_type or "").split(";")[0].strip().lower()
    if content_type == "application/json":
        data = _parse_json_body(request)
    else:
        if len(request.body) > MAX_BODY_BYTES:
            raise PromptRequestError("Request body is too large.")
        data = request.POST
    query = _require_str(data.get("q"), "q", max_chars=MAX_QUERY_CHARS)
    conversation = _parse_conversation(data.get("conversation"))
    backend_raw = data.get("bck")
    backend = (
        _require_str(backend_raw, "bck", max_chars=MAX_BACKEND_CHARS) or None
        if backend_raw not in (None, "")
        else None
    )
    first = _parse_first(data.get("first"))
    context = _parse_context(data.get("context"))
    return query, sanitize_conversation(conversation), backend, first, context


def _display_params(request: HttpRequest) -> tuple[str, str | None, bool]:
    query = request.GET.get("q", "")
    backend = request.GET.get("bck", "")
    first = request.GET.get("first") == "1"
    if not isinstance(query, str):
        query = ""
    if not isinstance(backend, str):
        backend = ""
    return query.strip(), backend.strip() or None, first


def _run_prompt(
    query: str,
    conversation: list,
    backend: str | None,
    first: bool,
    context: dict,
) -> list[dict[str, Any]]:
    kwargs: dict[str, Any] = {"first": first}
    allowed = getattr(settings, "AIPROVIDERS_ALLOWED_PROVIDERS", None)
    if allowed is not None:
        kwargs["allowed_providers"] = allowed
    if backend:
        kwargs["attribute_search"] = {"name": backend}
    if conversation:
        kwargs["conversation"] = conversation
    if context:
        kwargs["context"] = context
    results = []
    pvs = prompt_ai(query, **kwargs)
    for pv in pvs:
        payload = pv.get("result")
        if payload is None and "error" not in pv:
            try:
                payload = pv["provider"].response("prompt", output_format="json")
            except Exception:
                logger.exception(
                    "Failed to format prompt response for %s", pv.get("name")
                )
                payload = None
        content, usage = _extract_content_and_usage(payload) if payload else ("", None)
        provider = pv.get("provider")
        traces = list(payload.get("traces") or []) if isinstance(payload, dict) else []
        model_name = _traced_model_name(provider, traces)
        record_handle(
            instruction=query,
            conversation=conversation,
            context=context,
            provider_name=str(pv.get("name", "")),
            model_name=model_name,
            usage=usage,
            response={
                "content": content,
                "error": pv.get("error"),
                "raw": payload,
                "traces": list(payload.get("traces") or [])
                if isinstance(payload, dict)
                else [],
            },
        )
        results.append(
            {
                "provider_name": pv.get("name", ""),
                "content": content,
                "usage": usage,
                "response_time": pv.get("response_time", 0),
                "error": pv.get("error"),
            }
        )
    return results


@staff_member_required
@require_http_methods(["GET", "POST"])
def prompt(request: HttpRequest) -> HttpResponse:
    """Display the prompt page on GET; run a prompt only on POST."""
    if request.method == "GET":
        query, backend, first = _display_params(request)
        if request.GET.get("format") == "json":
            return JsonResponse(
                {
                    "results": [],
                    "count": 0,
                    "deprecated": _GET_DEPRECATION,
                },
                json_dumps_params={"ensure_ascii": False},
            )
        providers = AIProviderModel.objects.all()
        return render(
            request,
            "aiproviders/prompt_list.html",
            {
                "results": [],
                "query": query,
                "backend": backend,
                "first": first,
                "count": 0,
                "providers": providers,
                "get_deprecated": bool(query),
            },
        )

    wants_json = (request.content_type or "").startswith("application/json")
    try:
        query, conversation, backend, first, context = parse_prompt_post(request)
    except PromptRequestError as exc:
        if wants_json:
            return _error_response(exc)
        providers = AIProviderModel.objects.all()
        return render(
            request,
            "aiproviders/prompt_list.html",
            {
                "results": [],
                "query": request.POST.get("q", ""),
                "backend": request.POST.get("bck") or None,
                "first": request.POST.get("first") == "1",
                "count": 0,
                "providers": providers,
                "error": str(exc),
            },
            status=400,
        )

    results = _run_prompt(query, conversation, backend, first, context) if query else []
    if wants_json:
        return JsonResponse(
            {
                "results": [
                    {
                        "provider": r["provider_name"],
                        "content": r["content"],
                        "usage": r["usage"],
                        "response_time": r["response_time"],
                        "error": r["error"],
                    }
                    for r in results
                ],
                "count": len(results),
                "deprecated": (
                    "The prompt facade is kept for transition. "
                    "New turns should use /conversations/."
                ),
            },
            json_dumps_params={"ensure_ascii": False},
        )

    providers = AIProviderModel.objects.all()
    return render(
        request,
        "aiproviders/prompt_list.html",
        {
            "results": results,
            "query": query,
            "backend": backend,
            "first": first,
            "count": len(results),
            "providers": providers,
        },
    )
