"""Persist Handle traces for prompt calls."""

from __future__ import annotations

import json
import logging
from typing import Any

from .models import Handle

logger = logging.getLogger(__name__)


def _conversation_text(conversation: Any) -> str:
    if not conversation:
        return ""
    if isinstance(conversation, str):
        return conversation
    return json.dumps(conversation, ensure_ascii=False)


def record_handle(
    *,
    instruction: str,
    conversation: Any = None,
    context: dict[str, Any] | None = None,
    provider_name: str = "",
    model_name: str = "",
    usage: dict[str, Any] | None = None,
    response: Any = None,
) -> Handle | None:
    usage = usage or {}
    payload = response if isinstance(response, dict) else {"result": response}
    try:
        return Handle.objects.create(
            instruction=instruction,
            conversation=_conversation_text(conversation),
            context=context or {},
            provider=provider_name,
            model_name=model_name or provider_name or "unknown",
            input_tokens=int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0),
            output_tokens=int(
                usage.get("output_tokens") or usage.get("completion_tokens") or 0
            ),
            response=payload,
        )
    except Exception:
        logger.exception("Failed to persist Handle trace for %s", provider_name)
        return None
