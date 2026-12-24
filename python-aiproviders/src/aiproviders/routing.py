"""Select a provider for one LLM call from policy, capabilities, and retries."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from typing import Any

from aiproviders.exceptions import (
    AllCandidatesFailedError,
    NoTokenError,
    UnsupportedCapabilityError,
    is_recoverable_fallback_error,
)


@dataclass(frozen=True)
class Route:
    tier: str | None = None
    provider: str | None = None
    model: str | None = None
    requires: frozenset[str] = field(default_factory=frozenset)


@dataclass
class RoutingPolicy:
    allowed_providers: set[str] | None = None
    allowed_tools: set[str] | None = None
    routes: dict[str, Route] = field(default_factory=dict)
    max_tokens: int | None = None
    max_cost: float | None = None
    retry: bool = False
    max_attempts: int | None = None


class Router:
    """Dispatch one LLM payload to an allowed, capable provider."""

    def __init__(
        self,
        providers: list[Any],
        policy: RoutingPolicy | None = None,
    ) -> None:
        self.providers = list(providers)
        self.policy = policy or RoutingPolicy()
        self.last_provider: Any | None = None
        self.used_providers: list[Any] = []
        self.attempts: list[dict[str, str]] = []

    def __call__(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.dispatch(payload)

    def dispatch(self, payload: dict[str, Any]) -> dict[str, Any]:
        intent = str(payload.get("type") or "request")
        route = self.policy.routes.get(intent, Route())
        call = dict(payload)
        if route.tier and not call.get("tier"):
            call["tier"] = route.tier
        if route.model and not call.get("model"):
            call["model"] = route.model
        attempts_plan = _attempt_plan(self._candidates(route, call))
        errors: list[str] = []
        last_error: BaseException | None = None
        limit = self.policy.max_attempts or len(attempts_plan)
        for index, (provider, config_index) in enumerate(attempts_plan[:limit]):
            self._ensure_deadline()
            try:
                result = _run_with_config(provider, config_index, call)
            except Exception as exc:
                name = str(getattr(provider, "name", "") or "")
                self.attempts.append({"provider": name, "error": str(exc)})
                if not self.policy.retry or not is_recoverable_fallback_error(exc):
                    raise
                last_error = exc
                errors.append(f"{name}: {exc}")
                if _is_transient_network_error(exc) and index + 1 < min(
                    limit, len(attempts_plan)
                ):
                    _sleep_with_jitter(index)
                continue
            self.last_provider = provider
            if provider not in self.used_providers:
                self.used_providers.append(provider)
            return result
        detail = "; ".join(errors) if errors else "no provider answered"
        raise AllCandidatesFailedError(detail) from last_error

    def _candidates(self, route: Route, call: dict[str, Any]) -> list[Any]:
        allowed = self.policy.allowed_providers
        selected: list[Any] = []
        requested_model = str(call.get("model") or route.model or "")
        requested_tier = str(call.get("tier") or route.tier or "balanced")
        for provider in self.providers:
            name = str(getattr(provider, "name", "") or "")
            if allowed is not None and name not in allowed:
                continue
            if route.provider and name != route.provider:
                continue
            model_id = requested_model or _model_for(provider, requested_tier)
            capabilities = _model_capabilities(provider, model_id)
            if route.requires and not route.requires <= capabilities:
                continue
            if requested_model and not _model_available(provider, requested_model):
                continue
            selected.append(provider)
        if selected:
            return selected
        if route.provider:
            raise UnsupportedCapabilityError(
                f"Provider {route.provider} is unavailable or lacks required capabilities"
            )
        if route.requires:
            raise UnsupportedCapabilityError(
                "No allowed provider supports: " + ", ".join(sorted(route.requires))
            )
        raise NoTokenError("No allowed AI provider is available.")

    def _ensure_deadline(self) -> None:
        from aiproviders.runtime import current_execution_context

        context = current_execution_context()
        if context is None or context.deadline is None:
            return
        if time.monotonic() > context.deadline:
            raise TimeoutError("Run deadline exceeded")


def _config_indexes(provider: Any) -> list[int]:
    getter = getattr(provider, "get_config_indexes", None)
    if callable(getter):
        return list(getter())
    return [1]


def _attempt_plan(candidates: list[Any]) -> list[tuple[Any, int]]:
    plan: list[tuple[Any, int]] = []
    for provider in candidates:
        for config_index in _config_indexes(provider):
            plan.append((provider, config_index))
    return plan


def _run_with_config(
    provider: Any, config_index: int, call: dict[str, Any]
) -> dict[str, Any]:
    previous = getattr(provider, "config_index", 1)
    setter = getattr(provider, "use_config_index", None)
    try:
        if callable(setter):
            setter(config_index)
        return provider.run_llm_provider(call)
    finally:
        if callable(setter):
            setter(previous)


def _provider_capabilities(provider: Any) -> frozenset[str]:
    capabilities = getattr(provider, "capabilities", None)
    if callable(capabilities):
        return frozenset(capabilities())
    return frozenset({"chat"})


def _model_capabilities(provider: Any, model_id: str) -> frozenset[str]:
    spec_fn = getattr(provider, "get_model_spec", None)
    if callable(spec_fn) and model_id:
        spec = spec_fn(model_id)
        capabilities = getattr(spec, "capabilities", None)
        if capabilities:
            return frozenset(capabilities)
    return _provider_capabilities(provider)


def _model_for(provider: Any, tier: str) -> str:
    model_for = getattr(provider, "model_for", None)
    if callable(model_for):
        try:
            return str(model_for(tier) or "")
        except Exception:  # noqa: BLE001
            return ""
    return str(getattr(provider, "default_model", "") or "")


def _model_available(provider: Any, model_id: str) -> bool:
    spec_fn = getattr(provider, "get_model_spec", None)
    if not callable(spec_fn):
        return True
    try:
        return bool(spec_fn(model_id).available)
    except Exception:  # noqa: BLE001
        return True


def _is_transient_network_error(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    name = type(exc).__name__.lower()
    return "timeout" in name or "connection" in name


def _sleep_with_jitter(attempt: int) -> None:
    delay = min(0.2, 0.02 * (2**attempt)) + random.random() * 0.02
    time.sleep(delay)
