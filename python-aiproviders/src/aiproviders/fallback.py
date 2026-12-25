"""Per-call fallback across configured AI providers."""

from __future__ import annotations

import os
import time
from typing import Any

from providerkit.helpers import get_providers

from aiproviders.contracts import ExecutionContext, RunRequest
from aiproviders.exceptions import NoTokenError, is_recoverable_fallback_error
from aiproviders.policy import parse_limit
from aiproviders.providers import AIProviderBase
from aiproviders.routing import Router, RoutingPolicy, _provider_lock
from aiproviders.runtime import bind_execution_context, bind_llm_runner

_PROMPT_KEYS = (
    "conversation",
    "context",
    "max_steps",
    "intent",
    "output_type",
    "tier",
    "model",
    "budget",
    "request_id",
    "assistant_profile",
    "role",
    "skill",
    "skill_input",
    "scope",
    "registry",
    "definitions_dir",
    "allowed_skills",
    "allowed_tools",
)
_ALLOWED_ENV = "AIPROVIDERS_ALLOWED_PROVIDERS"


def prompt_compare(instruction: str, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
    """Run the same instruction on every allowed provider."""
    allowed = resolve_allowed_providers(kwargs.pop("allowed_providers", None))
    providers = _ready_providers(allowed=allowed, **kwargs)
    if not providers:
        raise NoTokenError("No configured AI provider is available.")
    results: list[dict[str, Any]] = []
    prompt_kwargs = _prompt_kwargs(kwargs)
    remaining_budget = dict(prompt_kwargs.get("budget") or {})
    envelope = ExecutionContext(
        run_id="compare",
        request=RunRequest(instruction=instruction),
        budget=dict(remaining_budget),
        started_at=time.monotonic(),
    )
    deadline_seconds = remaining_budget.get("deadline_seconds")
    if deadline_seconds is not None:
        parsed_deadline = parse_limit(deadline_seconds, label="deadline_seconds")
        started = envelope.started_at or time.monotonic()
        envelope.started_at = started
        envelope.deadline = started + float(parsed_deadline or 0)
    with bind_execution_context(envelope):
        return _run_compare(
            instruction,
            providers,
            prompt_kwargs,
            remaining_budget,
            envelope,
            results,
        )


def _run_compare(
    instruction: str,
    providers: list[AIProviderBase],
    prompt_kwargs: dict[str, Any],
    remaining_budget: dict[str, Any],
    envelope: ExecutionContext,
    results: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    for provider in providers:
        indexes = (
            provider.get_config_indexes()
            if hasattr(provider, "get_config_indexes")
            else [1]
        )
        previous = getattr(provider, "config_index", 1)
        lock = _provider_lock(provider)
        with lock:
            try:
                for config_index in indexes:
                    if (
                        envelope.deadline is not None
                        and time.monotonic() > envelope.deadline
                    ):
                        results.append(
                            {
                                "name": getattr(provider, "name", ""),
                                "provider": provider,
                                "config_index": config_index,
                                "error": "Run deadline exceeded",
                            }
                        )
                        continue
                    if hasattr(provider, "use_config_index"):
                        provider.use_config_index(config_index)
                    started = time.time()
                    item: dict[str, Any] = {
                        "name": getattr(provider, "name", ""),
                        "provider": provider,
                        "config_index": config_index,
                    }
                    call_kwargs = dict(prompt_kwargs)
                    if remaining_budget:
                        call_kwargs["budget"] = dict(remaining_budget)
                    try:
                        item["result"] = provider.prompt(instruction, **call_kwargs)
                    except Exception as exc:  # noqa: BLE001
                        item["error"] = str(exc)
                    item["response_time"] = round(time.time() - started, 3)
                    results.append(item)
                    remaining_budget = _remaining_compare_budget(
                        remaining_budget,
                        item.get("result"),
                        failed=bool(item.get("error")),
                    )
                    envelope.budget = dict(remaining_budget)
            finally:
                if hasattr(provider, "use_config_index"):
                    provider.use_config_index(previous)
    return results


def prompt_first(instruction: str, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
    """Run one agent loop and retry each LLM call on the next provider."""
    started = time.time()
    allowed = resolve_allowed_providers(kwargs.pop("allowed_providers", None))
    providers = _ready_providers(allowed=allowed, **kwargs)
    if not providers:
        raise NoTokenError("No configured AI provider is available.")
    host = providers[0]
    runner = Router(
        providers,
        RoutingPolicy(allowed_providers=allowed, retry=True),
    )
    for provider in providers:
        _reset_usage(provider)
    try:
        with bind_llm_runner(runner):
            result = host.prompt(instruction, **_prompt_kwargs(kwargs))
    except Exception as exc:
        if not is_recoverable_fallback_error(exc):
            raise
        return [
            {
                "name": getattr(host, "name", ""),
                "provider": host,
                "error": str(exc),
                "response_time": round(time.time() - started, 3),
            }
        ]
    last = _provider_from_traces(result, providers) or runner.last_provider or host
    last._usage = result.get("usage") or last._usage
    return [
        {
            "name": getattr(last, "name", ""),
            "provider": last,
            "result": result,
            "response_time": round(time.time() - started, 3),
        }
    ]


def resolve_allowed_providers(explicit: Any = None) -> set[str] | None:
    """Intersect execution and environment allowlists. None means unrestricted."""
    env_raw = os.getenv(_ALLOWED_ENV)
    env_allowed = None if env_raw is None else _parse_provider_names(env_raw)
    explicit_allowed = _parse_provider_names(explicit) if explicit is not None else None
    if env_allowed is None:
        return explicit_allowed
    if explicit_allowed is None:
        return env_allowed
    allowed = env_allowed & explicit_allowed
    if not allowed:
        raise NoTokenError("No provider is allowed by the current policy.")
    return allowed


def _parse_provider_names(value: Any) -> set[str]:
    if isinstance(value, str):
        names = [part.strip() for part in value.split(",")]
    elif isinstance(value, (list, tuple, set)):
        names = [str(item).strip() for item in value]
    else:
        raise ValueError(
            "allowed_providers must be a list of names or a comma-separated string"
        )
    return {name for name in names if name}


def _ready_providers(
    allowed: set[str] | None = None, **kwargs: Any
) -> list[AIProviderBase]:
    discovered = get_providers(
        lib_name="aiproviders",
        format="python",
        **{
            key: value
            for key, value in kwargs.items()
            if key not in {"instruction", *_PROMPT_KEYS, "first", "allowed_providers"}
        },
    )
    if isinstance(discovered, dict):
        discovered = list(discovered.values())
    candidates: list[AIProviderBase] = []
    for item in discovered or []:
        name = str(getattr(item, "name", "") or "")
        if allowed is not None and name not in allowed:
            continue
        candidates.append(item)
    if allowed is not None and not candidates:
        raise NoTokenError("No allowed AI provider is available.")
    ready: list[AIProviderBase] = []
    for item in candidates:
        try:
            if item.is_config_ready() and item.are_packages_installed():
                ready.append(item)
        except Exception:  # noqa: BLE001
            continue
    return ready or candidates


def _prompt_kwargs(kwargs: dict[str, Any]) -> dict[str, Any]:
    return {key: kwargs[key] for key in _PROMPT_KEYS if key in kwargs}


def _provider_from_traces(
    result: dict[str, Any], providers: list[AIProviderBase]
) -> AIProviderBase | None:
    traces = result.get("traces") if isinstance(result, dict) else None
    if not isinstance(traces, list):
        return None
    by_name = {str(getattr(item, "name", "") or ""): item for item in providers}
    for event in reversed(traces):
        if not isinstance(event, dict):
            continue
        if event.get("type") == "llm" and event.get("status") == "ok":
            found = by_name.get(str(event.get("provider") or ""))
            if found is not None:
                return found
    return None


def _remaining_compare_budget(
    budget: dict[str, Any], result: Any, *, failed: bool = False
) -> dict[str, Any]:
    if not budget:
        return budget
    remaining = dict(budget)
    usage = result.get("usage") if isinstance(result, dict) else None
    if not isinstance(usage, dict):
        if failed and (
            remaining.get("max_tokens") is not None
            or remaining.get("max_cost") is not None
        ):
            if remaining.get("max_tokens") is not None:
                remaining["max_tokens"] = 0
            if remaining.get("max_cost") is not None:
                remaining["max_cost"] = 0
        return remaining
    if remaining.get("max_tokens") is not None:
        used = int(usage.get("total_tokens") or 0)
        remaining["max_tokens"] = max(0, int(remaining["max_tokens"]) - used)
    if remaining.get("max_cost") is not None:
        cost = usage.get("total_cost")
        if cost is None:
            remaining["max_cost"] = 0
        else:
            remaining["max_cost"] = max(0.0, float(remaining["max_cost"]) - float(cost))
    return remaining


def _reset_usage(provider: AIProviderBase) -> None:
    provider._usage = {
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "total_cost": None,
        "steps": [],
    }
