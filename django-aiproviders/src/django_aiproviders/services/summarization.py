"""Build packed conversation context and persist versioned summaries."""

from __future__ import annotations

from typing import Any

from aiproviders.helpers import get_ai_provider, get_ai_providers
from aiproviders.helpers import prompt as prompt_ai
from aiproviders.policy import strictest_limit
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
        through_seq: int | None = None,
    ) -> tuple[list[dict[str, str]], dict[str, Any]]:
        policy = _policy_for_backend(conversation, backend)
        if messages is None:
            messages = self.store.load_messages(
                str(conversation.id),
                through_seq=through_seq,
                scope=scope,
            )
        summary = self.store.latest_summary(str(conversation.id), scope=scope)
        packed = pack_context(
            messages, instruction=instruction, summary=summary, policy=policy
        )
        usage: dict[str, Any] = {}
        passes = 0
        remaining = conversation_turn_budget(conversation)
        while packed.needs_compaction and passes < policy.max_passes:
            if remaining.get("max_tokens") == 0 or remaining.get("max_cost") == 0:
                break
            pass_usage = self.compact(
                conversation,
                scope,
                backend=backend,
                packed=packed,
                messages=messages,
                remaining=remaining,
            )
            usage = add_usage(usage, pass_usage)
            remaining = remaining_after_usage(remaining, pass_usage)
            conversation.refresh_from_db()
            messages = self.store.load_messages(
                str(conversation.id),
                through_seq=through_seq,
                scope=scope,
            )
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
        remaining: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        if remaining and (
            remaining.get("max_tokens") == 0 or remaining.get("max_cost") == 0
        ):
            return None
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
            prepared["history"],
            prepared["backend"],
            conversation=conversation,
            remaining=remaining,
        )
        if summarized is None:
            return None
        if not summarized.get("valid", True):
            record_handle(
                instruction="conversation_summary",
                conversation=prepared["history"],
                provider_name=summarized["provider_name"],
                model_name=summarized["model_name"],
                usage=summarized["usage"],
                response={
                    "content": summarized.get("rendered") or "",
                    "raw": summarized.get("payload"),
                    "kind": "summary",
                    "traces": summarized.get("traces") or [],
                    "error": summarized.get("error") or "invalid summary",
                },
                conversation_ref=conversation,
                status="failed",
                error={"message": summarized.get("error") or "invalid summary"},
            )
            return summarized.get("usage")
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
        backend = _select_summary_backend(backend, conversation=conversation)
        policy = _policy_for_backend(conversation, backend)
        if not policy.enabled or not backend:
            return None
        if messages is None:
            messages = self.store.load_messages(str(conversation.id), scope=scope)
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


def conversation_turn_budget(conversation: Conversation | None) -> dict[str, Any]:
    policy = dict(getattr(conversation, "policy", None) or {})
    budget: dict[str, Any] = {}
    if policy.get("max_tokens") is not None:
        budget["max_tokens"] = policy.get("max_tokens")
    if policy.get("max_cost") is not None:
        budget["max_cost"] = policy.get("max_cost")
    if policy.get("max_output_tokens") is not None:
        budget["max_output_tokens"] = policy.get("max_output_tokens")
    if policy.get("deadline_seconds") is not None:
        budget["deadline_seconds"] = policy.get("deadline_seconds")
    return budget


def _summary_budget(
    conversation: Conversation | None,
    remaining: dict[str, Any] | None = None,
) -> dict[str, Any]:
    policy = dict(getattr(conversation, "policy", None) or {})
    remaining = remaining or {}
    budget: dict[str, Any] = {}
    tokens = strictest_limit(
        policy.get("max_tokens"),
        getattr(settings, "AIPROVIDERS_SUMMARY_MAX_TOKENS", None),
        remaining.get("max_tokens"),
    )
    cost = strictest_limit(
        policy.get("max_cost"),
        getattr(settings, "AIPROVIDERS_SUMMARY_MAX_COST", None),
        remaining.get("max_cost"),
    )
    if tokens is not None:
        budget["max_tokens"] = tokens
    if cost is not None:
        budget["max_cost"] = cost
    return budget


def add_usage(
    left: dict[str, Any] | None, right: dict[str, Any] | None
) -> dict[str, Any]:
    if not right:
        return dict(left or {})
    if not left:
        return dict(right)
    merged: dict[str, Any] = {
        "input_tokens": int(left.get("input_tokens") or 0)
        + int(right.get("input_tokens") or 0),
        "output_tokens": int(left.get("output_tokens") or 0)
        + int(right.get("output_tokens") or 0),
        "total_tokens": int(left.get("total_tokens") or 0)
        + int(right.get("total_tokens") or 0),
        "total_cost": None,
    }
    left_cost = left.get("total_cost")
    right_cost = right.get("total_cost")
    if left_cost is not None and right_cost is not None:
        merged["total_cost"] = float(left_cost) + float(right_cost)
    return merged


def remaining_after_usage(
    budget: dict[str, Any] | None, usage: dict[str, Any] | None
) -> dict[str, Any]:
    remaining = dict(budget or {})
    if not remaining or not usage:
        return remaining
    if remaining.get("max_tokens") is not None:
        remaining["max_tokens"] = max(
            0, int(remaining["max_tokens"]) - int(usage.get("total_tokens") or 0)
        )
    if remaining.get("max_cost") is not None:
        cost = usage.get("total_cost")
        if cost is None:
            remaining["max_cost"] = 0
        else:
            remaining["max_cost"] = max(0.0, float(remaining["max_cost"]) - float(cost))
    return remaining


def _summary_prompt_kwargs(
    history: list[dict[str, str]],
    backend: str | None,
    conversation: Conversation | None,
    remaining: dict[str, Any] | None = None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "intent": "conversation_summary",
        "tier": "light",
        "output_type": "json",
        "conversation": history,
        "first": True,
    }
    budget = _summary_budget(conversation, remaining)
    if budget:
        kwargs["budget"] = budget
    allowed = _summary_allowlist(conversation)
    if allowed is not None:
        kwargs["allowed_providers"] = sorted(allowed)
    if backend:
        kwargs["attribute_search"] = {"name": backend}
    return kwargs


def _summary_payload(first: dict[str, Any]) -> Any:
    payload = first.get("result")
    if payload is None and first.get("provider") is not None:
        try:
            payload = first["provider"].response("prompt", output_format="json")
        except Exception:  # noqa: BLE001
            payload = None
    return payload


def _summarize_prefix(
    history: list[dict[str, str]],
    backend: str | None,
    *,
    conversation: Conversation | None = None,
    remaining: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    try:
        results = prompt_ai(
            "Write the conversation summary for the provided prefix.",
            **_summary_prompt_kwargs(history, backend, conversation, remaining),
        )
    except Exception:  # noqa: BLE001
        return None
    first = results[0] if results else {}
    payload = _summary_payload(first)
    content, usage = _extract_content_and_usage(payload) if payload else ("", None)
    traces = list(payload.get("traces") or []) if isinstance(payload, dict) else []
    from django_aiproviders.views.prompt import _traced_model_name

    base = {
        "payload": payload,
        "usage": usage,
        "provider_name": str(first.get("name") or backend or ""),
        "model_name": _traced_model_name(first.get("provider"), traces),
        "traces": traces,
        "valid": True,
    }
    try:
        parsed = parse_summary_payload(
            payload if isinstance(payload, dict) else content
        )
        base["rendered"] = render_summary_content(parsed)
        return base
    except Exception as exc:  # noqa: BLE001
        base["valid"] = False
        base["rendered"] = content
        base["error"] = str(exc)
        return base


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


def _policy_for_backend(
    conversation: Conversation, backend: str | None
) -> ContextPolicy:
    policy = policy_from_settings(conversation)
    window = _model_context_window(backend, conversation=conversation)
    if window is None:
        return policy
    return ContextPolicy(
        context_window=min(policy.context_window, window),
        output_reserve=policy.output_reserve,
        system_tokens=policy.system_tokens,
        tools_tokens=policy.tools_tokens,
        margin=policy.margin,
        threshold=policy.threshold,
        min_recent_messages=policy.min_recent_messages,
        max_passes=policy.max_passes,
        enabled=policy.enabled,
    )


def _model_context_window(
    backend: str | None, conversation: Conversation | None = None
) -> int | None:
    names = [backend] if backend else _allowed_summary_candidates(conversation)
    windows: list[int] = []
    for name in names:
        if not name:
            continue
        try:
            provider = get_ai_provider(attribute_search={"name": name})
        except Exception:  # noqa: BLE001
            continue
        spec_fn = getattr(provider, "get_model_spec", None)
        if not callable(spec_fn):
            continue
        try:
            window = spec_fn().context_window
        except Exception:  # noqa: BLE001
            continue
        if window:
            windows.append(int(window))
    return min(windows) if windows else None


def _budget_alert(usage: dict[str, Any] | None) -> str | None:
    if not usage:
        return None
    if usage.get("total_cost") is None:
        return "summary cost unknown"
    return None
