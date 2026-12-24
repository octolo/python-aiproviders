"""Persist Handle traces for prompt calls."""

from __future__ import annotations

import json
import logging
from typing import Any

from django.db import transaction

from .models import Handle, HandleStep

logger = logging.getLogger(__name__)

MAX_TRACE_CHARS = 8000
MAX_CONTEXT_VALUE_CHARS = 500
_SECRET_MARKERS = (
    "password",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "csrf",
    "credential",
)


def _clip(value: str, limit: int = MAX_TRACE_CHARS) -> str:
    if len(value) <= limit:
        return value
    return value[: limit - 1] + "…"


def _is_secret_key(key: str) -> bool:
    lowered = key.lower()
    return any(marker in lowered for marker in _SECRET_MARKERS)


def sanitize_context(context: dict[str, Any] | None) -> dict[str, Any]:
    """Drop secrets and oversized widget values from a stored context."""
    if not context:
        return {}
    clean: dict[str, Any] = {}
    looks_like_widget = "type" in context or "placeholder" in context
    for key, value in context.items():
        name = str(key)
        if _is_secret_key(name):
            continue
        if looks_like_widget and name == "value":
            continue
        if isinstance(value, str):
            clean[name] = _clip(value, MAX_CONTEXT_VALUE_CHARS)
        elif isinstance(value, (int, float, bool)) or value is None:
            clean[name] = value
        elif isinstance(value, dict):
            clean[name] = sanitize_context(value)
        else:
            clean[name] = _clip(
                json.dumps(value, ensure_ascii=False), MAX_CONTEXT_VALUE_CHARS
            )
    return clean


def sanitize_conversation(conversation: Any) -> list[Any]:
    if not conversation:
        return []
    if not isinstance(conversation, list):
        return []
    cleaned: list[Any] = []
    for item in conversation:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if not isinstance(role, str) or not isinstance(content, str):
            continue
        cleaned.append({"role": role[:40], "content": _clip(content)})
    return cleaned


def _conversation_text(conversation: Any) -> str:
    if not conversation:
        return ""
    if isinstance(conversation, str):
        return _clip(conversation)
    return _clip(json.dumps(conversation, ensure_ascii=False))


def _sanitize_response(response: Any) -> dict[str, Any]:
    payload = response if isinstance(response, dict) else {"result": response}
    clipped: dict[str, Any] = {}
    for key, value in payload.items():
        if _is_secret_key(str(key)):
            continue
        if isinstance(value, str):
            clipped[key] = _clip(value)
        else:
            encoded = json.dumps(value, ensure_ascii=False, default=str)
            clipped[key] = value if len(encoded) <= MAX_TRACE_CHARS else _clip(encoded)
    return clipped


def record_handle(
    *,
    instruction: str,
    conversation: Any = None,
    context: dict[str, Any] | None = None,
    provider_name: str = "",
    model_name: str = "",
    usage: dict[str, Any] | None = None,
    response: Any = None,
    conversation_ref: Any = None,
    triggering_message: Any = None,
    run_id: str = "",
    request_id: str = "",
    status: str = "completed",
    error: dict[str, Any] | None = None,
) -> Handle | None:
    usage = usage or {}
    try:
        handle = Handle.objects.create(
            instruction=_clip(instruction or ""),
            conversation=_conversation_text(
                sanitize_conversation(conversation) or conversation
            ),
            context=sanitize_context(context),
            provider=provider_name,
            model_name=model_name or provider_name or "unknown",
            input_tokens=int(
                usage.get("input_tokens") or usage.get("prompt_tokens") or 0
            ),
            output_tokens=int(
                usage.get("output_tokens") or usage.get("completion_tokens") or 0
            ),
            response=_sanitize_response(response),
            conversation_ref=conversation_ref,
            triggering_message=triggering_message,
            run_id=run_id or "",
            request_id=request_id or "",
            status=status or "completed",
            error=error or {},
        )
    except Exception:
        logger.exception("Failed to persist Handle trace for %s", provider_name)
        return None
    try:
        with transaction.atomic():
            _record_steps(handle, response)
    except Exception:
        logger.exception("Failed to persist Handle steps for %s", provider_name)
    return handle


def _record_steps(handle: Handle, response: Any) -> None:
    payload = response if isinstance(response, dict) else {}
    traces = payload.get("traces") or []
    if not isinstance(traces, list):
        return
    steps = []
    for index, item in enumerate(traces, 1):
        if not isinstance(item, dict):
            continue
        steps.append(_step_from_trace(handle, item, index))
    if steps:
        HandleStep.objects.bulk_create(steps)


def _step_from_trace(handle: Handle, item: dict[str, Any], index: int) -> HandleStep:
    usage = item.get("usage") if isinstance(item.get("usage"), dict) else None
    error = item.get("error")
    if isinstance(error, str):
        error_payload = {"message": _clip(error, MAX_CONTEXT_VALUE_CHARS)}
    elif isinstance(error, dict):
        error_payload = sanitize_context(error)
    else:
        error_payload = {}
    duration = item.get("duration_ms")
    return HandleStep(
        handle=handle,
        order=int(item.get("order") or index),
        event_type=str(item.get("type") or item.get("event_type") or "")[:40],
        attempt=int(item.get("attempt") or 1),
        intent=str(item.get("intent") or "")[:80],
        provider=str(item.get("provider") or handle.provider or "")[:80],
        model_name=str(item.get("model") or item.get("model_name") or "")[:255],
        tier=str(item.get("tier") or "")[:20],
        duration_ms=int(duration) if duration not in (None, "") else None,
        usage=usage,
        cost=item.get("cost")
        if item.get("cost") is not None
        else item.get("total_cost"),
        status=str(item.get("status") or "ok")[:20],
        error=error_payload,
        input_excerpt=_excerpt(item.get("input") or item.get("instruction")),
        output_excerpt=_excerpt(item.get("output") or item.get("result")),
        skill_step_id=str(item.get("skill_step_id") or "")[:63],
    )


def _excerpt(value: Any) -> str:
    if value in (None, ""):
        return ""
    if isinstance(value, str):
        return _clip(value, MAX_CONTEXT_VALUE_CHARS)
    return _clip(
        json.dumps(value, ensure_ascii=False, default=str), MAX_CONTEXT_VALUE_CHARS
    )
