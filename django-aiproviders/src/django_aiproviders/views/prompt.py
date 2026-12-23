"""Views for prompt (AI provider search)."""

from __future__ import annotations

import json
import logging
from typing import Any

from aiproviders.helpers import prompt as prompt_ai
from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render

from ..models import AIProviderModel
from ..traces import record_handle

logger = logging.getLogger(__name__)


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

    usage = None
    candidates: list[Any] = []
    if isinstance(data.get("Result"), dict):
        candidates.append(data["Result"])
        usage = data["Result"].get("usage")
    raw = data.get("raw")
    if isinstance(raw, dict):
        if isinstance(raw.get("result"), dict):
            candidates.append(raw["result"])
        if usage is None:
            usage = raw.get("usage")
    candidates.append(data)

    content = ""
    for candidate in candidates:
        content = _as_text(candidate)
        if content:
            break
        if isinstance(candidate, dict) and usage is None:
            usage = candidate.get("usage")
    return content, usage if isinstance(usage, dict) else None


def _get_prompt_params(
    request: HttpRequest,
) -> tuple[str, list, str | None, bool, dict]:
    """Extract q, conversation, backend, first, context from GET or POST (JSON)."""
    if request.method == "POST":
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            data = {}
        query = (data.get("q") or "").strip()
        conv = data.get("conversation")
        conversation = conv if isinstance(conv, list) else []
        backend = (data.get("bck") or "").strip() or None
        first = data.get("first") in (True, "1", 1)
        ctx = data.get("context")
        context = ctx if isinstance(ctx, dict) else {}
        return query, conversation, backend, first, context
    query = request.GET.get("q", "").strip()
    backend = request.GET.get("bck", "").strip() or None
    first = request.GET.get("first") == "1"
    conv_param = request.GET.get("conversation", "")
    conversation = []
    if conv_param:
        try:
            conversation = json.loads(conv_param)
        except json.JSONDecodeError:
            pass
    context = {}
    return query, conversation, backend, first, context


@staff_member_required
def prompt(request: HttpRequest) -> HttpResponse:
    """Run prompt via AI providers.

    GET: Page HTML or ?q=...&format=json (legacy)
    POST: JSON body {q, conversation?, bck?, first?} -> JSON response
    """
    format_type = (
        request.GET.get("format", "html") if request.method == "GET" else "json"
    )
    query, conversation, backend, first, context = _get_prompt_params(request)
    if request.method == "POST":
        format_type = "json"

    results = []

    if query:
        kwargs: dict[str, Any] = {"first": first}
        if backend:
            kwargs["attribute_search"] = {"name": backend}
        if conversation:
            kwargs["conversation"] = conversation
        if context:
            kwargs["context"] = context
        pvs = prompt_ai(query, **kwargs)
        for pv in pvs:
            response_raw = None
            if "error" not in pv:
                try:
                    response_raw = pv["provider"].response(
                        "prompt", output_format="json"
                    )
                except Exception:
                    logger.exception(
                        "Failed to format prompt response for %s", pv.get("name")
                    )
                    response_raw = None
            content, usage = (
                _extract_content_and_usage(response_raw) if response_raw else ("", None)
            )
            provider = pv.get("provider")
            model_name = ""
            if provider is not None:
                model_name = str(getattr(provider, "default_model", "") or "")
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
                    "raw": response_raw,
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

    if format_type == "json":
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
            },
            json_dumps_params={"ensure_ascii": False},
        )

    providers = AIProviderModel.objects.all()
    template_context = {
        "results": results,
        "query": query,
        "backend": backend,
        "first": first,
        "count": len(results),
        "providers": providers,
    }
    return render(request, "aiproviders/prompt_list.html", template_context)
