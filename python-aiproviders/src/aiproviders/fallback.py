"""Per-call fallback across configured AI providers."""

from __future__ import annotations

import time
from typing import Any

from providerkit.helpers import get_providers

from aiproviders.exceptions import NoTokenError
from aiproviders.providers import AIProviderBase

_PROMPT_KEYS = (
    "conversation",
    "context",
    "max_steps",
    "intent",
    "output_type",
    "tier",
)


def prompt_first(instruction: str, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
    """Run one agent loop and retry each LLM call on the next provider."""
    started = time.time()
    providers = _ready_providers(**kwargs)
    if not providers:
        raise NoTokenError("No configured AI provider is available.")
    host = providers[0]
    runner = _CallFallback(providers)
    for provider in providers:
        _reset_usage(provider)
    host._llm_runner = runner
    try:
        result = host.prompt(instruction, **_prompt_kwargs(kwargs))
    except Exception as exc:  # noqa: BLE001
        return [
            {
                "name": getattr(host, "name", ""),
                "provider": host,
                "error": str(exc),
                "response_time": round(time.time() - started, 3),
            }
        ]
    finally:
        host._llm_runner = None
    last = runner.last_provider or host
    _merge_usage(last, runner.used_providers or [host])
    result["usage"] = last._usage
    _cache_prompt_result(last, result)
    return [
        {
            "name": getattr(last, "name", ""),
            "provider": last,
            "result": result,
            "response_time": round(time.time() - started, 3),
        }
    ]


class _CallFallback:
    def __init__(self, providers: list[AIProviderBase]) -> None:
        self.providers = providers
        self.used_providers: list[AIProviderBase] = []
        self.last_provider: AIProviderBase | None = None

    def __call__(self, payload: dict[str, Any]) -> dict[str, Any]:
        errors: list[str] = []
        for provider in self.providers:
            try:
                result = provider.run_llm_provider(payload)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{getattr(provider, 'name', '')}: {exc}")
                continue
            self.last_provider = provider
            if provider not in self.used_providers:
                self.used_providers.append(provider)
            return result
        detail = "; ".join(errors) if errors else "no provider answered"
        raise NoTokenError(detail)


def _ready_providers(**kwargs: Any) -> list[AIProviderBase]:
    discovered = get_providers(
        lib_name="aiproviders",
        format="python",
        **{
            key: value
            for key, value in kwargs.items()
            if key not in {"instruction", *_PROMPT_KEYS, "first"}
        },
    )
    if isinstance(discovered, dict):
        discovered = list(discovered.values())
    ready: list[AIProviderBase] = []
    fallback: list[AIProviderBase] = []
    for item in discovered or []:
        fallback.append(item)
        try:
            if item.is_config_ready() and item.are_packages_installed():
                ready.append(item)
        except Exception:  # noqa: BLE001
            continue
    return ready or fallback


def _prompt_kwargs(kwargs: dict[str, Any]) -> dict[str, Any]:
    return {key: kwargs[key] for key in _PROMPT_KEYS if key in kwargs}


def _reset_usage(provider: AIProviderBase) -> None:
    provider._usage = {
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "total_cost": 0.0,
        "steps": [],
    }


def _merge_usage(target: AIProviderBase, providers: list[AIProviderBase]) -> None:
    merged = {
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "total_cost": 0.0,
        "steps": [],
    }
    for provider in providers:
        usage = getattr(provider, "_usage", None) or {}
        merged["input_tokens"] += int(usage.get("input_tokens") or 0)
        merged["output_tokens"] += int(usage.get("output_tokens") or 0)
        merged["total_tokens"] += int(usage.get("total_tokens") or 0)
        merged["total_cost"] += float(usage.get("total_cost") or 0.0)
        merged["steps"].extend(usage.get("steps") or [])
    target._usage = merged


def _cache_prompt_result(provider: AIProviderBase, result: dict[str, Any]) -> None:
    if not hasattr(provider, "_service_results_cache"):
        provider._service_results_cache = {}
    provider._service_results_cache["prompt"] = {
        "result": result,
        "failed": False,
    }
