"""Select a provider for one LLM call from policy, capabilities, and retries."""

from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from aiproviders.exceptions import (
    AllCandidatesFailedError,
    PolicyDeniedError,
    ProviderTimeoutError,
    UnsupportedCapabilityError,
    is_recoverable_fallback_error,
)
from aiproviders.policy import (
    copy_allowlist,
    env_allowed_providers,
    intersect_allowlists,
    parse_limit,
    required_capabilities,
    strictest_limit,
)

_PROVIDER_LOCKS: dict[int, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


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
    max_output_tokens: int | None = None
    retry: bool = False
    max_attempts: int | None = None


def copy_policy(policy: RoutingPolicy | None) -> RoutingPolicy | None:
    if policy is None:
        return None
    return RoutingPolicy(
        allowed_providers=copy_allowlist(policy.allowed_providers),
        allowed_tools=copy_allowlist(policy.allowed_tools),
        routes=dict(policy.routes),
        max_tokens=policy.max_tokens,
        max_cost=policy.max_cost,
        max_output_tokens=policy.max_output_tokens,
        retry=policy.retry,
        max_attempts=policy.max_attempts,
    )


def validate_routing_policy(policy: RoutingPolicy | None) -> RoutingPolicy | None:
    """Validate numeric ceilings on a routing policy without mutating the caller."""
    copied = copy_policy(policy)
    if copied is None:
        return None
    max_tokens = parse_limit(copied.max_tokens, integer=True, label="max_tokens")
    max_output_tokens = parse_limit(
        copied.max_output_tokens, integer=True, label="max_output_tokens"
    )
    max_attempts = parse_limit(copied.max_attempts, integer=True, label="max_attempts")
    copied.max_tokens = None if max_tokens is None else int(max_tokens)
    copied.max_output_tokens = (
        None if max_output_tokens is None else int(max_output_tokens)
    )
    copied.max_cost = parse_limit(copied.max_cost, label="max_cost")
    copied.max_attempts = None if max_attempts is None else int(max_attempts)
    return copied


def merge_required(left: str | None, right: str | None, label: str) -> str | None:
    if left and right and left != right:
        raise ValueError(f"Conflicting required {label}: {left} != {right}")
    return left or right


def merge_route(left: Route, right: Route) -> Route:
    return Route(
        tier=left.tier or right.tier,
        provider=merge_required(left.provider, right.provider, "provider"),
        model=merge_required(left.model, right.model, "model"),
        requires=frozenset(left.requires) | frozenset(right.requires),
    )


def merge_routes(
    left: dict[str, Route] | None, right: dict[str, Route] | None
) -> dict[str, Route]:
    merged = dict(left or {})
    for name, route in dict(right or {}).items():
        current = merged.get(name)
        merged[name] = route if current is None else merge_route(current, route)
    return merged


def merge_policies(*policies: RoutingPolicy | None) -> RoutingPolicy:
    """Intersect allowlists and keep the strictest defined ceilings."""
    allowed: set[str] | None = None
    tools: set[str] | None = None
    routes: dict[str, Route] = {}
    max_tokens = None
    max_cost = None
    max_output_tokens = None
    max_attempts = None
    retry = False
    for policy in policies:
        if policy is None:
            continue
        policy = validate_routing_policy(policy)
        if policy is None:
            continue
        allowed = intersect_allowlists(allowed, policy.allowed_providers)
        tools = intersect_allowlists(tools, policy.allowed_tools)
        routes = merge_routes(routes, policy.routes)
        max_tokens = strictest_limit(max_tokens, policy.max_tokens)
        max_cost = strictest_limit(max_cost, policy.max_cost)
        max_output_tokens = strictest_limit(max_output_tokens, policy.max_output_tokens)
        max_attempts = strictest_limit(max_attempts, policy.max_attempts)
        retry = retry or bool(policy.retry)
    return RoutingPolicy(
        allowed_providers=allowed,
        allowed_tools=tools,
        routes=routes,
        max_tokens=max_tokens,
        max_cost=max_cost,
        max_output_tokens=max_output_tokens,
        retry=retry,
        max_attempts=max_attempts,
    )


def apply_env_allowlist(policy: RoutingPolicy) -> RoutingPolicy:
    allowed = intersect_allowlists(policy.allowed_providers, env_allowed_providers())
    return RoutingPolicy(
        allowed_providers=allowed,
        allowed_tools=copy_allowlist(policy.allowed_tools),
        routes=dict(policy.routes),
        max_tokens=policy.max_tokens,
        max_cost=policy.max_cost,
        max_output_tokens=policy.max_output_tokens,
        retry=policy.retry,
        max_attempts=policy.max_attempts,
    )


class Router:
    """Dispatch one LLM payload to an allowed, capable provider."""

    def __init__(
        self,
        providers: list[Any],
        policy: RoutingPolicy | None = None,
        parent: Any = None,
    ) -> None:
        self.providers = list(providers)
        self.policy = policy or RoutingPolicy()
        self.parent = parent
        self.last_provider: Any | None = None
        self.used_providers: list[Any] = []
        self.attempts: list[dict[str, str]] = []

    def __call__(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.dispatch(payload)

    def dispatch(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            return self._dispatch(payload)
        finally:
            self._sync_parent()

    def _dispatch(self, payload: dict[str, Any]) -> dict[str, Any]:
        intent = str(payload.get("type") or "request")
        route = self.policy.routes.get(intent, Route())
        call = dict(payload)
        _apply_route(call, route)
        attempts_plan = _attempt_plan(self._candidates(route, call))
        errors: list[str] = []
        last_error: BaseException | None = None
        planned = len(attempts_plan)
        if self.policy.max_attempts is not None:
            planned = min(planned, max(0, int(self.policy.max_attempts)))
        if planned == 0:
            raise PolicyDeniedError("No allowed AI provider is available.")
        for index, (provider, config_index) in enumerate(attempts_plan[:planned]):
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
                    planned, len(attempts_plan)
                ):
                    _sleep_with_jitter(index)
                continue
            self.last_provider = provider
            if provider not in self.used_providers:
                self.used_providers.append(provider)
            return result
        if planned == 0:
            raise PolicyDeniedError("No allowed AI provider is available.")
        detail = "; ".join(errors) if errors else "no provider answered"
        raise AllCandidatesFailedError(detail) from last_error

    def _sync_parent(self) -> None:
        parent = self.parent
        if parent is None:
            return
        parent.last_provider = self.last_provider
        parent.used_providers = list(self.used_providers)
        parent.attempts = list(self.attempts)

    def _candidates(self, route: Route, call: dict[str, Any]) -> list[Any]:
        selected = [
            provider
            for provider in self.providers
            if _provider_matches(provider, self.policy, route, call)
        ]
        if selected:
            return selected
        _raise_no_candidates(self.policy, route, call)
        return selected

    def _ensure_deadline(self) -> None:
        from aiproviders.runtime import current_execution_context

        context = current_execution_context()
        if context is None or context.deadline is None:
            return
        if time.monotonic() > context.deadline:
            raise ProviderTimeoutError("Run deadline exceeded")


def _provider_matches(
    provider: Any, policy: RoutingPolicy, route: Route, call: dict[str, Any]
) -> bool:
    allowed = intersect_allowlists(policy.allowed_providers, env_allowed_providers())
    name = str(getattr(provider, "name", "") or "")
    if allowed is not None and name not in allowed:
        return False
    if route.provider and name != route.provider:
        return False
    requested_model = str(call.get("model") or route.model or "")
    requested_tier = str(call.get("tier") or route.tier or "balanced")
    needed = required_capabilities(call) | frozenset(route.requires)
    model_id = requested_model or _model_for(provider, requested_tier)
    capabilities = _model_capabilities(provider, model_id)
    if needed and not needed <= capabilities:
        return False
    if requested_model and not _model_available(provider, requested_model):
        return False
    return True


def _raise_no_candidates(
    policy: RoutingPolicy, route: Route, call: dict[str, Any]
) -> None:
    allowed = intersect_allowlists(policy.allowed_providers, env_allowed_providers())
    needed = required_capabilities(call) | frozenset(route.requires)
    if allowed is not None and not allowed:
        raise PolicyDeniedError("No allowed AI provider is available.")
    if route.provider:
        raise UnsupportedCapabilityError(
            f"Provider {route.provider} is unavailable or lacks required capabilities"
        )
    if needed - {"chat"}:
        raise UnsupportedCapabilityError(
            "No allowed provider supports: " + ", ".join(sorted(needed - {"chat"}))
        )
    raise PolicyDeniedError("No allowed AI provider is available.")


def _apply_route(call: dict[str, Any], route: Route) -> None:
    if route.tier and not call.get("tier"):
        call["tier"] = route.tier
    if route.model:
        requested = str(call.get("model") or "")
        if requested and requested != route.model:
            raise UnsupportedCapabilityError(
                "Forced model is incompatible with the required route"
            )
        call["model"] = route.model


def _provider_lock(provider: Any) -> threading.RLock:
    key = id(provider)
    with _LOCKS_GUARD:
        lock = _PROVIDER_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _PROVIDER_LOCKS[key] = lock
        return lock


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
    setter = getattr(provider, "use_config_index", None)
    from aiproviders.runtime import current_execution_context

    context = current_execution_context()
    if context is not None and context.deadline is not None:
        if time.monotonic() > context.deadline:
            raise ProviderTimeoutError("Run deadline exceeded")
    lock = _provider_lock(provider)
    with lock:
        previous = getattr(provider, "config_index", 1)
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
        try:
            spec = spec_fn(model_id)
        except Exception:  # noqa: BLE001
            return frozenset({"chat"})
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
        return False


def _is_transient_network_error(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    name = type(exc).__name__.lower()
    return "timeout" in name or "connection" in name


def _sleep_with_jitter(attempt: int) -> None:
    from aiproviders.runtime import current_execution_context

    delay = min(0.2, 0.02 * (2**attempt)) + random.random() * 0.02
    context = current_execution_context()
    if context is not None and context.deadline is not None:
        remaining = context.deadline - time.monotonic()
        if remaining <= 0:
            raise ProviderTimeoutError("Run deadline exceeded")
        delay = min(delay, remaining)
    time.sleep(delay)
