"""Build packed conversation context and persist versioned summaries."""

from __future__ import annotations

from typing import Any

from aiproviders.helpers import get_ai_provider, get_ai_providers
from aiproviders.helpers import prompt as prompt_ai
from aiproviders.summarization import (
    ContextOverflowError,
    ContextPolicy,
    compaction_slice,
    pack_context,
    parse_summary_payload,
    render_summary_content,
    summary_covers_without_gap,
)
from django.conf import settings

from django_aiproviders.memory import DjangoMemoryStore
from django_aiproviders.models import Conversation, ConversationSummary
from django_aiproviders.scope import ConversationScope
from django_aiproviders.traces import record_handle
from django_aiproviders.views.prompt import _extract_content_and_usage


def _policy_value(raw: dict[str, Any], key: str, setting: str, default: Any) -> Any:
    value = raw.get(key)
    if value in (None, ""):
        value = getattr(settings, setting, default)
    return default if value in (None, "") else value


def policy_from_settings(conversation: Conversation | None = None) -> ContextPolicy:
    raw = dict(getattr(conversation, "policy", None) or {})
    return ContextPolicy(
        context_window=int(
            _policy_value(raw, "context_window", "AIPROVIDERS_CONTEXT_WINDOW", 8192)
        ),
        output_reserve=int(
            _policy_value(raw, "output_reserve", "AIPROVIDERS_OUTPUT_RESERVE", 1024)
        ),
        system_tokens=int(
            _policy_value(raw, "system_tokens", "AIPROVIDERS_SYSTEM_TOKENS", 256)
        ),
        threshold=float(
            _policy_value(
                raw, "summary_threshold", "AIPROVIDERS_SUMMARY_THRESHOLD", 0.7
            )
        ),
        min_recent_messages=int(
            _policy_value(
                raw, "min_recent_messages", "AIPROVIDERS_MIN_RECENT_MESSAGES", 8
            )
        ),
        max_passes=int(
            _policy_value(
                raw, "summary_max_passes", "AIPROVIDERS_SUMMARY_MAX_PASSES", 2
            )
        ),
        enabled=bool(
            raw.get(
                "summarization",
                getattr(settings, "AIPROVIDERS_SUMMARIZATION", True),
            )
        ),
    )


class SummarizationService:
    def __init__(self, store: DjangoMemoryStore | None = None) -> None:
        self.store = store or DjangoMemoryStore()

    def pack_for_turn(
        self,
        conversation: Conversation,
        scope: ConversationScope,
        *,
        instruction: str,
        backend: str | None = None,
        messages: list[dict[str, Any]] | None = None,
    ) -> tuple[list[dict[str, str]], dict[str, Any]]:
        policy = policy_from_settings(conversation)
        messages = messages or self.store.load_messages(
            str(conversation.id), scope=scope
        )
        summary = self.store.latest_summary(str(conversation.id), scope=scope)
        packed = pack_context(
            messages, instruction=instruction, summary=summary, policy=policy
        )
        usage: dict[str, Any] = {}
        passes = 0
        while packed.needs_compaction and passes < policy.max_passes:
            usage = (
                self.compact(
                    conversation,
                    scope,
                    backend=backend,
                    packed=packed,
                    messages=messages,
                )
                or usage
            )
            conversation.refresh_from_db()
            messages = self.store.load_messages(str(conversation.id), scope=scope)
            summary = self.store.latest_summary(str(conversation.id), scope=scope)
            packed = pack_context(
                messages, instruction=instruction, summary=summary, policy=policy
            )
            passes += 1
        if packed.estimated_tokens > packed.usable_tokens:
            raise ContextOverflowError("Conversation context exceeds the model window")
        meta = {
            "estimated_tokens": packed.estimated_tokens,
            "usable_tokens": packed.usable_tokens,
            "summary_usage": usage,
            "budget_alert": _budget_alert(usage),
        }
        return packed.conversation, meta

    def compact(
        self,
        conversation: Conversation,
        scope: ConversationScope,
        *,
        backend: str | None = None,
        packed=None,
        messages: list[dict[str, Any]] | None = None,
        force: bool = False,
    ) -> dict[str, Any] | None:
        prepared = self._prepare_compact(
            conversation,
            scope,
            backend=backend,
            packed=packed,
            messages=messages,
            force=force,
        )
        if prepared is None:
            return None
        summarized = _summarize_prefix(
            prepared["history"], prepared["backend"], conversation=conversation
        )
        if summarized is None:
            return None
        return self._store_compacted_summary(conversation, scope, prepared, summarized)

    def _prepare_compact(
        self,
        conversation: Conversation,
        scope: ConversationScope,
        *,
        backend: str | None,
        packed,
        messages: list[dict[str, Any]] | None,
        force: bool = False,
    ) -> dict[str, Any] | None:
        policy = policy_from_settings(conversation)
        backend = _select_summary_backend(backend, conversation=conversation)
        if not policy.enabled or not backend:
            return None
        messages = messages or self.store.load_messages(
            str(conversation.id), scope=scope
        )
        summary = self.store.latest_summary(str(conversation.id), scope=scope)
        packed = packed or pack_context(
            messages,
            instruction="",
            summary=summary,
            policy=policy,
        )
        if not force and not packed.needs_compaction:
            return None
        slice_messages = compaction_slice(messages, packed)
        if not slice_messages:
            return None
        previous_through = (
            int(summary.get("covered_through_seq") or 0) if summary else 0
        )
        covered_through = int(slice_messages[-1]["sequence"])
        if not summary_covers_without_gap(previous_through, 1, covered_through):
            return None
        return {
            "history": _summary_history(summary, packed, slice_messages),
            "previous_through": previous_through,
            "covered_through": covered_through,
            "snapshot_version": conversation.version,
            "backend": backend,
        }

    def _store_compacted_summary(
        self,
        conversation: Conversation,
        scope: ConversationScope,
        prepared: dict[str, Any],
        summarized: dict[str, Any],
    ) -> dict[str, Any] | None:
        handle = record_handle(
            instruction="conversation_summary",
            conversation=prepared["history"],
            provider_name=summarized["provider_name"],
            model_name=summarized["model_name"],
            usage=summarized["usage"],
            response={
                "content": summarized["rendered"],
                "raw": summarized["payload"],
                "kind": "summary",
                "traces": summarized["traces"],
            },
            conversation_ref=conversation,
            status="completed",
        )
        try:
            self.store.save_summary(
                {
                    "conversation_id": str(conversation.id),
                    "covered_from_seq": 1,
                    "covered_through_seq": prepared["covered_through"],
                    "content": summarized["rendered"],
                    "expected_covered_through": prepared["previous_through"] or None,
                    "provider": summarized["provider_name"],
                    "model_name": summarized["model_name"],
                    "usage": summarized["usage"],
                    "prompt_version": "conversation_summary.v1",
                },
                expected_version=prepared["snapshot_version"],
                scope=scope,
            )
        except ValueError:
            return summarized["usage"]
        _attach_summary_id(handle, conversation)
        return summarized["usage"] or {}


def _select_summary_backend(
    backend: str | None, *, conversation: Conversation | None = None
) -> str | None:
    if backend:
        if _backend_blocked(backend, conversation) or not _backend_supports_summary(
            backend
        ):
            return None
        return backend
    for name in _allowed_summary_candidates(conversation):
        if _backend_supports_summary(name):
            return name
    return None


def _allowed_summary_candidates(
    conversation: Conversation | None = None,
) -> list[str]:
    allowed_names = _summary_allowlist(conversation)
    try:
        discovered = get_ai_providers(format="python")
    except Exception:  # noqa: BLE001
        return []
    if isinstance(discovered, dict):
        providers = list(discovered.values())
    elif isinstance(discovered, list):
        providers = discovered
    else:
        return []
    names: list[str] = []
    for provider in providers:
        name = str(getattr(provider, "name", "") or "")
        if not name:
            continue
        if allowed_names is not None and name not in allowed_names:
            continue
        names.append(name)
    return names


def _summary_allowlist(conversation: Conversation | None) -> set[str] | None:
    allowed = getattr(settings, "AIPROVIDERS_ALLOWED_PROVIDERS", None)
    names = None
    if allowed is not None:
        names = {
            part.strip()
            for part in (allowed.split(",") if isinstance(allowed, str) else allowed)
            if str(part).strip()
        }
    policy = dict(getattr(conversation, "policy", None) or {})
    profile_allowed = policy.get("allowed_providers")
    if profile_allowed is None:
        return names
    profile_names = {str(item).strip() for item in profile_allowed if str(item).strip()}
    if names is None:
        return profile_names
    return names & profile_names


def _backend_blocked(
    backend: str | None, conversation: Conversation | None = None
) -> bool:
    if not backend:
        return False
    allowed_names = _summary_allowlist(conversation)
    if allowed_names is None:
        return False
    return backend not in allowed_names


def _backend_supports_summary(backend: str | None) -> bool:
    if not backend:
        return True
    try:
        provider = get_ai_provider(attribute_search={"name": backend})
    except Exception:  # noqa: BLE001
        return True
    formats = list(getattr(provider, "available_formats", None) or [])
    return "json" in formats


def _summary_history(summary, packed, slice_messages) -> list[dict[str, str]]:
    history: list[dict[str, str]] = []
    if summary:
        history.append(
            {
                "role": "user",
                "content": packed.summary_text or str(summary.get("content") or ""),
            }
        )
    history.extend(
        {"role": item["role"], "content": item["content"]} for item in slice_messages
    )
    return history


def _summarize_prefix(
    history: list[dict[str, str]],
    backend: str | None,
    *,
    conversation: Conversation | None = None,
) -> dict[str, Any] | None:
    kwargs: dict[str, Any] = {
        "intent": "conversation_summary",
        "tier": "light",
        "output_type": "json",
        "conversation": history,
        "first": True,
    }
    allowed = _summary_allowlist(conversation)
    if allowed is not None:
        kwargs["allowed_providers"] = sorted(allowed)
    if backend:
        kwargs["attribute_search"] = {"name": backend}
    try:
        results = prompt_ai(
            "Write the conversation summary for the provided prefix.",
            **kwargs,
        )
    except Exception:  # noqa: BLE001
        return None
    first = results[0] if results else {}
    payload = first.get("result")
    if payload is None and first.get("provider") is not None:
        try:
            payload = first["provider"].response("prompt", output_format="json")
        except Exception:  # noqa: BLE001
            payload = None
    content, usage = _extract_content_and_usage(payload) if payload else ("", None)
    try:
        parsed = parse_summary_payload(
            payload if isinstance(payload, dict) else content
        )
        rendered = render_summary_content(parsed)
    except Exception:  # noqa: BLE001
        return None
    provider = first.get("provider")
    traces = list(payload.get("traces") or []) if isinstance(payload, dict) else []
    from django_aiproviders.views.prompt import _traced_model_name

    return {
        "rendered": rendered,
        "payload": payload,
        "usage": usage,
        "provider_name": str(first.get("name") or backend or ""),
        "model_name": _traced_model_name(provider, traces),
        "traces": traces,
    }


def _attach_summary_id(handle, conversation: Conversation) -> None:
    if handle is None:
        return
    latest = (
        ConversationSummary.objects.filter(conversation=conversation)
        .order_by("-created_at")
        .first()
    )
    if latest is None:
        return
    handle.response = {
        **(handle.response if isinstance(handle.response, dict) else {}),
        "summary_id": str(latest.id),
    }
    handle.save(update_fields=["response", "updated_at"])


def _budget_alert(usage: dict[str, Any] | None) -> str | None:
    if not usage:
        return None
    if usage.get("total_cost") is None:
        return "summary cost unknown"
    return None
