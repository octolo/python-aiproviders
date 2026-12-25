from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable
from copy import deepcopy
from functools import lru_cache
from typing import Any

from providerkit.providers.base import ProviderBase

from aiproviders.exceptions import (
    BudgetExceededError,
    NoTokenError,
    PolicyDeniedError,
    ProviderTimeoutError,
    StructuredOutputError,
    has_usable_llm_response,
    no_token_error_from,
)
from aiproviders.policy import (
    affordable_output_tokens,
    env_allowed_providers,
    strictest_limit,
)
from aiproviders.pricing import estimate_cost, lookup_price
from aiproviders.runtime import current_execution_context, current_llm_runner
from aiproviders.summarization import estimate_tokens
from aiproviders.tools import ToolRegistry

_SAFE_JSON_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")
_OPTIONAL_MODEL_KEYS = ("MODEL_LIGHT", "MODEL_BALANCED", "MODEL_HEAVY")


@lru_cache(maxsize=64)
def _load_json(folder: str, name: str) -> dict[str, Any]:
    if not _SAFE_JSON_NAME.match(folder) or not _SAFE_JSON_NAME.match(name):
        raise ValueError(f"Invalid JSON resource name: {folder}/{name}")
    current_dir = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(current_dir, folder, f"{name}.json")
    with open(path, encoding="utf-8") as file:
        return json.load(file)


def _usage_cost(usage: dict[str, Any]) -> float | None:
    if "total_cost" not in usage:
        return None
    cost = usage.get("total_cost")
    if cost is None:
        return None
    return float(cost)


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.monotonic() - started) * 1000))


def _estimate_payload_tokens(payload: dict[str, Any]) -> int:
    parts = [str(payload.get("instruction") or "")]
    conversation = payload.get("conversation") or []
    if isinstance(conversation, list):
        for item in conversation:
            if isinstance(item, dict):
                parts.append(str(item.get("content") or ""))
            else:
                parts.append(str(item))
    for key in (
        "context",
        "skill_catalog",
        "formats",
        "formats_descriptions",
        "intents",
        "schema",
        "labels",
        "system",
        "role",
        "skill",
    ):
        value = payload.get(key)
        if value:
            parts.append(str(value))
    return sum(estimate_tokens(part) for part in parts)


def _call_model(provider: Any, payload: dict[str, Any] | None = None) -> str:
    requested = str((payload or {}).get("model") or "").strip()
    if requested:
        return requested
    spec_fn = getattr(provider, "get_model_spec", None)
    if callable(spec_fn):
        try:
            return str(spec_fn().model_id or "")
        except Exception:  # noqa: BLE001
            pass
    return str(getattr(provider, "default_model", "") or "")


def _model_price(provider: Any, model_id: str) -> dict[str, Any] | None:
    spec_fn = getattr(provider, "get_model_spec", None)
    if callable(spec_fn):
        try:
            spec = spec_fn(model_id or None)
        except Exception:  # noqa: BLE001
            spec = None
        price = getattr(spec, "price", None) if spec is not None else None
        if price is not None:
            return price
    return lookup_price(str(getattr(provider, "name", "") or ""), model_id)


def _model_cost_unknown(provider: Any, model_id: str = "") -> bool:
    return _model_price(provider, model_id or _call_model(provider)) is None


def effective_output_limit(
    provider: Any,
    context: Any,
    estimated_input: int,
    *,
    model_id: str = "",
) -> int | None:
    """Return the output ceiling that must be sent with this attempt."""
    declared = None if context is None else context.budget.get("max_output_tokens")
    getter = getattr(provider, "max_output_tokens_for", None)
    model = model_id or _call_model(provider)
    model_limit = getter(model) if callable(getter) else None
    remaining_tokens = None
    if context is not None and context.budget.get("max_tokens") is not None:
        used = int(context.aggregated_usage().get("total_tokens") or 0)
        remaining_tokens = max(
            0, int(context.budget["max_tokens"]) - used - max(0, int(estimated_input))
        )
    cost_limit = None
    if context is not None and context.budget.get("max_cost") is not None:
        price = _model_price(provider, model)
        if price is None:
            raise BudgetExceededError(
                "Cost is unknown; monetary budget cannot be enforced"
            )
        usage = context.aggregated_usage()
        spent = float(usage["total_cost"] or 0)
        remaining_cost = float(context.budget["max_cost"]) - spent
        cost_limit = affordable_output_tokens(remaining_cost, estimated_input, price)
    return strictest_limit(declared, model_limit, remaining_tokens, cost_limit)


def _output_reserve(provider: Any, context: Any, estimated_input: int = 0) -> int:
    limit = effective_output_limit(
        provider, context, estimated_input, model_id=_call_model(provider)
    )
    if limit is None:
        return 256
    return max(0, int(limit))


def _estimate_next_cost(
    provider: Any, estimated_input: int, output_tokens: int, model_id: str = ""
) -> float | None:
    model = model_id or _call_model(provider)
    estimated = estimate_cost(
        str(getattr(provider, "name", "") or ""),
        model,
        {
            "input_tokens": max(0, int(estimated_input)),
            "output_tokens": max(0, int(output_tokens)),
            "total_cost": None,
        },
    )
    if not estimated or estimated.get("total_cost") is None:
        return None
    return float(estimated["total_cost"])


def reserve_monetary_budget(
    provider: Any, estimated_input: int, *, model_id: str = ""
) -> None:
    """Refuse a billable call when the next estimated cost cannot fit."""
    context = current_execution_context()
    if context is None:
        return
    max_cost = context.budget.get("max_cost")
    if max_cost is None:
        return
    if float(max_cost) <= 0:
        raise BudgetExceededError("Cost budget exceeded")
    usage = context.aggregated_usage()
    if usage["steps"] and usage["total_cost"] is None:
        raise BudgetExceededError("Cost is unknown; monetary budget cannot be enforced")
    model = model_id or _call_model(provider)
    if _model_cost_unknown(provider, model):
        raise BudgetExceededError("Cost is unknown; monetary budget cannot be enforced")
    spent = float(usage["total_cost"] or 0)
    remaining = float(max_cost) - spent
    output_tokens = _output_reserve(provider, context, estimated_input)
    estimated = _estimate_next_cost(provider, estimated_input, output_tokens, model)
    if estimated is None:
        raise BudgetExceededError("Cost is unknown; monetary budget cannot be enforced")
    reservation = {
        "input_tokens": estimated_input,
        "output_tokens": output_tokens,
        "total_cost": estimated,
        "cost_status": "estimated",
        "model": model,
    }
    if context.reservations:
        context.reservations[-1] = reservation
    else:
        context.reservations.append(reservation)
    context.estimated_usage.append(reservation)
    if remaining <= 0 or estimated > remaining or output_tokens <= 0:
        raise BudgetExceededError("Cost budget exceeded")


def _merge_cost(current: float | None, addition: float | None) -> float | None:
    if addition is None:
        return None
    if current is None:
        return addition
    return current + addition


def _optional_text(value: Any) -> str | None:
    text = str(value or "").strip()
    return text or None


def _require_choice(value: str, choices: list[str], label: str) -> None:
    known = list(dict.fromkeys(choices))
    if value not in known:
        raise ValueError(f"Unknown {label}: {value}. Choices: {', '.join(known)}")


def _load_schema(name: str) -> dict[str, Any]:
    try:
        return _load_json("schemas", name)
    except FileNotFoundError:
        if name.endswith(".schema"):
            raise
        return _load_json("schemas", f"{name}.schema")


def _public_json(data: dict[str, Any]) -> dict[str, Any]:
    """Return an independent copy of a cached JSON resource."""
    return deepcopy(data)


class AIProviderBase(ProviderBase):
    CONFIDENCE_THRESHOLD = 0.6
    optional_config_keys = list(_OPTIONAL_MODEL_KEYS)

    _default_services_cfg = {
        "prompt": {
            "label": "Prompt",
            "description": "Prompt",
            "fields": {
                "result": {
                    "label": "Result",
                    "description": "Result",
                    "format": "dict[str, Any]",
                },
            },
        },
        "run_llm_provider": {
            "label": "Run LLM Provider",
            "description": "Run LLM Provider",
            "fields": {
                "result": {
                    "label": "Result",
                    "description": "Result",
                    "format": "dict[str, Any]",
                },
            },
        },
        "get_models": {
            "label": "Get Models",
            "description": "List LLM models",
            "fields": {
                "id": {"label": "ID", "description": "Model ID", "format": "str"},
                "object": {
                    "label": "Object",
                    "description": "Object type",
                    "format": "str",
                },
                "owner": {
                    "label": "Owner",
                    "description": "Model owner",
                    "format": "str",
                },
                "created_at": {
                    "label": "Created At",
                    "description": "Created timestamp",
                    "format": "str",
                },
                "default": {
                    "label": "Default",
                    "description": "Default model marker",
                    "format": "str",
                },
            },
        },
    }
    ai_actions = {
        "extract": {"label": "Extract", "description": "Extract"},
        "generate": {"label": "Generate", "description": "Generate"},
        "summarize": {"label": "Summarize", "description": "Summarize"},
        "conversation_summary": {
            "label": "Conversation summary",
            "description": "Summarize a conversation prefix",
        },
        "translate": {"label": "Translate", "description": "Translate"},
        "classify": {"label": "Classify", "description": "Classify"},
        "analyze": {"label": "Analyze", "description": "Analyze"},
        "detect": {"label": "Detect", "description": "Detect"},
        "verify": {"label": "Verify", "description": "Verify"},
        "validate": {"label": "Validate", "description": "Validate"},
        "enhance": {"label": "Enhance", "description": "Enhance"},
        "optimize": {"label": "Optimize", "description": "Optimize"},
        "chat": {"label": "Chat", "description": "Chat"},
        "action": {"label": "Action", "description": "Action"},
    }
    ai_fields = {
        "instruction": {
            "label": "Instruction",
            "description": "Instruction",
            "format": "str",
        },
        "conversation": {
            "label": "Conversation",
            "description": "Conversation",
            "format": "list[dict[str, Any]]",
        },
        "context": {
            "label": "Context",
            "description": "Context",
            "format": "dict[str, Any]",
        },
        "next": {
            "label": "Next Instruction",
            "description": "Next Instruction",
            "format": "str",
        },
    }

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._memory: dict[str, Any] = {
            "history": [],
            "state": {},
        }
        self._usage: dict[str, Any] = {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "total_cost": None,
            "steps": [],
        }
        self.tools: dict[str, Callable[..., Any]] = {}
        self._tool_registry = ToolRegistry()

    def _declared_config_keys(self) -> list[str]:
        keys = list(getattr(self, "config_keys", []) or [])
        for key in _OPTIONAL_MODEL_KEYS:
            if key not in keys:
                keys.append(key)
        return keys

    def _filter_config(self, config: dict[str, Any]) -> dict[str, Any]:
        allowed = self._declared_config_keys()
        if not allowed:
            return dict(config)
        checker = getattr(self, "_config_key_allowed", None)
        if callable(checker):
            return {key: config[key] for key in config if checker(key, allowed)}
        allowed_keys = set(allowed)
        return {key: config[key] for key in allowed_keys if key in config}

    def get_config_keys(self) -> list[str]:
        return self._declared_config_keys()

    def check_config_keys(
        self, config: dict[str, Any] | None = None
    ) -> dict[str, bool]:
        status = super().check_config_keys(config)
        for key in _OPTIONAL_MODEL_KEYS:
            status[key] = True
        return status

    @property
    def models(self) -> list[dict[str, Any]]:
        """Fetch available models from provider.

        Tier mapping lives on ``model_tiers``. During the transition,
        ``get_model_tiers()`` still accepts a legacy ``models`` dict.
        """
        return self.get_models()

    def get_models(self, **kwargs: Any) -> list[dict[str, Any]]:
        """Fetch available models from provider."""
        return []

    def get_action(self, action_name: str) -> dict[str, Any]:
        """Load action template (prompt) from actions/."""
        return _public_json(_load_json("actions", action_name))

    def get_action_template(
        self, action_name: str, output_type: str = "json"
    ) -> dict[str, str]:
        """Load action + format instruction from formats/. All actions support all formats."""
        action = self.get_action(action_name)
        system = action.get("system", "")
        user = action.get("user", "")
        fmt_config = self.get_output_type(output_type)
        format_instruction = fmt_config.get("instruction", "")
        if format_instruction:
            system = f"{system} {format_instruction}".strip()
        return {"system": system, "user": user}

    def get_output_type(self, output_type: str) -> dict[str, Any]:
        """Load response type config (json, xml, csv, html, text) from formats/."""
        return _public_json(_load_json("formats", output_type))

    def get_schema(self, schema_name: str) -> dict[str, Any]:
        return _public_json(_load_schema(schema_name))

    def get_combined_schema(self, action: str, output_type: str) -> dict[str, Any]:
        """Load schema for action+format. Falls back to action schema for json."""
        combined = f"{action}.{output_type}"
        try:
            return _public_json(_load_json("schemas", combined))
        except FileNotFoundError:
            pass
        if output_type == "json":
            return _public_json(_load_schema(f"{action}.schema"))
        return _public_json(_load_schema("base_action.schema"))

    @property
    def available_intents(self) -> list[str]:
        return list(self.ai_actions.keys())

    @property
    def available_formats(self) -> list[str]:
        """Formats from formats/ folder: json, xml, csv, html, text."""
        return ["json", "xml", "csv", "html", "text"]

    def get_formats_descriptions(self) -> str:
        """Format names with descriptions to help planner choose (e.g. richtext context → html)."""
        parts = []
        for name in self.available_formats:
            cfg = self.get_output_type(name)
            desc = cfg.get("description", name)
            parts.append(f"{name}: {desc}")
        return "; ".join(parts)

    def _accumulate_usage(self, usage: dict[str, Any], intent: str = "request") -> None:
        """Add usage to totals and append step."""
        if not usage:
            return
        context = current_execution_context()
        if context is not None:
            context.record_usage(usage, intent=intent)
            return
        inp = usage.get("input_tokens") or usage.get("prompt_tokens", 0)
        out = usage.get("output_tokens") or usage.get("completion_tokens", 0)
        total = usage.get("total_tokens") or (inp + out)
        cost = _usage_cost(usage)
        self._usage["input_tokens"] += inp
        self._usage["output_tokens"] += out
        self._usage["total_tokens"] += total
        self._usage["total_cost"] = _merge_cost(self._usage.get("total_cost"), cost)
        self._usage["steps"].append(
            {
                "intent": intent,
                "input_tokens": inp,
                "output_tokens": out,
                "total_tokens": total,
                "cost": cost,
            }
        )

    def _ensure_policy_allows_call(self, payload: dict[str, Any]) -> None:
        context = current_execution_context()
        name = str(getattr(self, "name", "") or "")
        env_allowed = env_allowed_providers()
        if env_allowed is not None and name not in env_allowed:
            raise PolicyDeniedError("Provider is not allowed by the current policy")
        if context is None:
            return
        policy = getattr(context, "policy", None)
        allowed = (
            getattr(policy, "allowed_providers", None) if policy is not None else None
        )
        if allowed is not None and name not in allowed:
            raise PolicyDeniedError("Provider is not allowed by the current policy")
        requested_model = str(payload.get("model") or "")
        routes = getattr(policy, "routes", None) if policy is not None else None
        intent = str(payload.get("type") or "")
        if isinstance(routes, dict) and intent in routes:
            route = routes[intent]
            route_provider = getattr(route, "provider", None)
            route_model = getattr(route, "model", None)
            if route_provider and route_provider != name:
                raise PolicyDeniedError("Provider is not allowed by the current route")
            if route_model and requested_model and requested_model != route_model:
                raise PolicyDeniedError("Model is not allowed by the current route")

    def _check_budget(self, payload: dict[str, Any] | None = None) -> None:
        context = current_execution_context()
        if context is None:
            return
        if context.deadline is not None and time.monotonic() > context.deadline:
            raise ProviderTimeoutError("Run deadline exceeded")
        usage = context.aggregated_usage()
        estimated = _estimate_payload_tokens(payload or {})
        context.reserved_input_tokens = estimated
        max_tokens = context.budget.get("max_tokens")
        if max_tokens is not None:
            if int(max_tokens) <= 0:
                raise BudgetExceededError("Token budget exceeded")
            remaining = int(max_tokens) - int(usage["total_tokens"])
            if remaining <= 0 or remaining <= estimated:
                raise BudgetExceededError("Token budget exceeded")
        max_cost = context.budget.get("max_cost")
        if max_cost is None:
            return
        reserve_monetary_budget(
            self, estimated, model_id=_call_model(self, payload or {})
        )

    def run_llm_provider(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Dispatch to provider impl and accumulate usage from each response."""
        intent = payload.get("type", "request")
        payload_copy = {**payload}
        context = current_execution_context()
        self._ensure_policy_allows_call(payload)
        self._check_budget(payload)
        started = time.monotonic()
        try:
            response = self._run_llm_provider_impl(payload_copy)
        except NoTokenError as exc:
            self._record_llm_trace(
                intent,
                payload,
                status="error",
                error=str(exc),
                duration_ms=_elapsed_ms(started),
            )
            raise
        except StructuredOutputError as exc:
            usage = getattr(exc, "usage", None) or {}
            if usage:
                self._accumulate_usage(usage, intent=intent)
            self._record_llm_trace(
                intent,
                payload,
                status="error",
                usage=usage,
                error=str(exc),
                duration_ms=_elapsed_ms(started),
            )
            raise
        except Exception as exc:
            wrapped = no_token_error_from(
                exc, provider=str(getattr(self, "name", "") or "")
            )
            self._record_llm_trace(
                intent,
                payload,
                status="error",
                error=str(wrapped or exc),
                duration_ms=_elapsed_ms(started),
            )
            if wrapped is not None:
                raise wrapped from exc
            raise
        usage = response.get("usage", {}) if isinstance(response, dict) else {}
        self._record_response_usage(intent, usage, context)
        self._raise_if_deadline_exceeded(context)
        if not has_usable_llm_response(response, intent=str(intent or "")):
            self._record_llm_trace(
                intent,
                payload,
                status="error",
                usage=usage,
                error="returned no tokens",
                duration_ms=_elapsed_ms(started),
            )
            raise NoTokenError(
                f"Provider {getattr(self, 'name', '')} returned no tokens"
            )
        self._record_llm_trace(
            intent,
            payload,
            status="ok",
            usage=usage,
            duration_ms=_elapsed_ms(started),
        )
        if context is not None:
            context.attempts.append(
                {
                    "provider": str(getattr(self, "name", "") or ""),
                    "intent": intent,
                    "status": "ok",
                }
            )
        return response

    def _record_response_usage(
        self,
        intent: str,
        usage: dict[str, Any],
        context: Any,
    ) -> None:
        if usage:
            self._accumulate_usage(usage, intent=intent)
            return
        if context is None:
            return
        if (
            context.budget.get("max_cost") is None
            and context.budget.get("max_tokens") is None
        ):
            return
        context.unknown_usage = True
        context.record_usage(
            {
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "total_cost": None,
                "cost_status": "unknown",
            },
            intent=intent,
        )

    def _raise_if_deadline_exceeded(self, context: Any) -> None:
        if context is None or context.deadline is None:
            return
        if time.monotonic() > context.deadline:
            raise ProviderTimeoutError("Run deadline exceeded")

    def _record_llm_trace(
        self,
        intent: str,
        payload: dict[str, Any],
        *,
        status: str,
        usage: dict[str, Any] | None = None,
        error: str | None = None,
        duration_ms: int | None = None,
    ) -> None:
        context = current_execution_context()
        if context is None:
            return
        usage_payload = dict(usage or {})
        event: dict[str, Any] = {
            "type": "llm",
            "intent": intent,
            "provider": str(getattr(self, "name", "") or ""),
            "model": context.last_model or payload.get("model"),
            "tier": context.last_tier or payload.get("tier"),
            "status": status,
            "usage": usage_payload,
            "attempt": len(context.attempts) + 1,
            "duration_ms": duration_ms,
            "cost": usage_payload.get("total_cost") if usage_payload else None,
        }
        if error:
            event["error"] = error
        skill_step = getattr(context, "skill_step", None)
        if skill_step is not None:
            event["skill_step_id"] = skill_step.id
        context.record_trace(event)

    def _call_llm(self, payload: dict[str, Any]) -> dict[str, Any]:
        runner = current_llm_runner()
        if callable(runner):
            return runner(payload)
        return self.run_llm_provider(payload)

    def _run_llm_provider_impl(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Provider-specific LLM call. Override in subclasses (e.g. Scaleway)."""
        raise NotImplementedError

    def plan(
        self,
        instruction: str,
        conversation: list[dict[str, Any]] | None = None,
        context: dict[str, Any] | None = None,
        tier: str | None = None,
        model: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Plan intent + format based on instruction, context and conversation. Falls back to chat+json if confidence low."""
        payload = {
            "type": "planner",
            "instruction": instruction,
            "conversation": conversation,
            "context": context,
            "intents": [*self._planner_intents(), *self._available_tool_names()],
            "formats": self.available_formats_for_plan(),
            "formats_descriptions": self.get_formats_descriptions(),
        }
        if tier:
            payload["tier"] = tier
        if model:
            payload["model"] = model
        result = self._call_llm(payload)
        intent, output_type, confidence = self._validated_plan(result)
        if confidence < self.CONFIDENCE_THRESHOLD:
            fallback_format = self.available_formats_for_plan()[0]
            return {
                "intent": "chat",
                "format": fallback_format,
                "confidence": confidence,
            }
        return {
            "intent": intent,
            "format": output_type,
            "confidence": confidence,
            **result,
        }

    def _validated_plan(self, result: dict[str, Any]) -> tuple[str, str, float]:
        intent = result.get("intent")
        output_type = result.get("format")
        confidence = result.get("confidence")
        if not isinstance(intent, str) or not intent.strip():
            raise ValueError("Planner intent is missing or invalid")
        _require_choice(
            intent,
            [*self._planner_intents(), *self._available_tool_names()],
            "intent",
        )
        if not isinstance(output_type, str) or not output_type.strip():
            raise ValueError("Planner format is missing or invalid")
        _require_choice(output_type, self.available_formats, "format")
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
            raise ValueError("Planner confidence is missing or invalid")
        confidence_value = float(confidence)
        if confidence_value < 0 or confidence_value > 1:
            raise ValueError("Planner confidence must be between 0 and 1")
        return intent, output_type, confidence_value

    def execute(
        self,
        intent: str,
        instruction: str,
        conversation: list[dict[str, Any]] | None = None,
        context: dict[str, Any] | None = None,
        output_type: str | None = None,
        tier: str | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        """Execute intent with output_type. Uses run_llm_provider() → provider+model."""
        output_type = output_type or "json"
        if intent in self.tools:
            if intent not in self._available_tool_names():
                raise PolicyDeniedError(f"Tool not allowed: {intent}")
            arguments = None
            if isinstance(context, dict):
                raw_args = context.get("tool_arguments")
                if isinstance(raw_args, dict):
                    arguments = raw_args
            return self.run_tool(intent, instruction, arguments=arguments)
        payload = {
            "type": intent,
            "instruction": instruction,
            "conversation": conversation,
            "context": context,
            "output_type": output_type,
        }
        if tier:
            payload["tier"] = tier
        if model:
            payload["model"] = model
        return self._call_llm(payload)

    def _default_output_type(self, intent: str) -> str:
        if intent == "classify":
            return "json"
        return "text"

    def _planner_intents(self) -> list[str]:
        context = current_execution_context()
        allowed = (
            getattr(context, "allowed_actions", None) if context is not None else None
        )
        if allowed is None:
            return list(self.available_intents)
        return [name for name in self.available_intents if name in allowed]

    def available_formats_for_plan(self) -> list[str]:
        context = current_execution_context()
        skill = (
            getattr(context, "selected_skill", None) if context is not None else None
        )
        if skill is not None and getattr(skill, "mode", "") == "instructions":
            return [skill.output_type]
        return list(self.available_formats)

    def _available_tool_names(self) -> list[str]:
        context = current_execution_context()
        policy = getattr(context, "policy", None) if context is not None else None
        allowed = getattr(policy, "allowed_tools", None) if policy is not None else None
        return self._tool_registry.names(allowed)

    def register_tool(
        self,
        name: str,
        func: Callable[..., Any],
        *,
        description: str = "",
        parameters: dict[str, Any] | None = None,
        side_effects: bool = False,
        idempotent: bool = True,
        timeout_seconds: float | None = None,
    ) -> None:
        self.tools[name] = func
        self._tool_registry.register_callable(
            name,
            func,
            description=description,
            parameters=parameters,
            side_effects=side_effects,
            idempotent=idempotent,
            timeout_seconds=timeout_seconds,
        )

    def run_tool(
        self,
        name: str,
        instruction: str,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        context = current_execution_context()
        if context is not None and context.deadline is not None:
            if time.monotonic() > context.deadline:
                raise ProviderTimeoutError("Run deadline exceeded")
        if name not in self._available_tool_names():
            raise PolicyDeniedError(f"Tool not allowed: {name}")
        spec = self._tool_registry.get(name)
        call_key = (name, instruction)
        if (
            context is not None
            and spec.side_effects
            and not spec.idempotent
            and call_key in context.tool_calls
        ):
            raise ValueError(f"Refusing to retry non-idempotent tool: {name}")
        if context is not None and spec.side_effects and not spec.idempotent:
            context.tool_calls.add(call_key)
            context.record_trace(
                {
                    "type": "tool",
                    "intent": name,
                    "status": "started",
                    "side_effects": True,
                }
            )
        result = self._tool_registry.run(name, instruction, arguments=arguments)
        if context is not None:
            context.tool_calls.add(call_key)
            context.record_trace(
                {
                    "type": "tool",
                    "intent": name,
                    "status": "ok",
                    "side_effects": spec.side_effects,
                }
            )
        return result

    def prompt(
        self,
        instruction: str | None = None,
        conversation: list[dict[str, Any]] | None = None,
        context: dict[str, Any] | None = None,
        max_steps: int = 8,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Agent loop: plan -> execute -> memory -> next or stop."""
        instruction = instruction or kwargs.get("instruction", "")
        forced_intent = str(kwargs.get("intent") or "").strip()
        forced_format = str(kwargs.get("output_type") or "").strip()
        forced_tier = str(kwargs.get("tier") or "").strip()
        forced_model = str(kwargs.get("model") or "").strip()
        if forced_intent:
            _require_choice(
                forced_intent,
                [*self.available_intents, *self._available_tool_names()],
                "intent",
            )
        if forced_format:
            _require_choice(forced_format, self.available_formats, "format")
        if forced_tier:
            _require_choice(forced_tier, ["light", "balanced", "heavy"], "tier")

        from aiproviders.agent import Agent
        from aiproviders.contracts import RunRequest

        self._memory = {"history": [], "state": {}}
        self._usage = {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "total_cost": None,
            "steps": [],
        }
        request = RunRequest(
            instruction=instruction,
            conversation=conversation,
            intent=forced_intent or None,
            model=forced_model or None,
            tier=forced_tier or None,
            output_type=forced_format or None,
            context=context,
            request_id=str(kwargs.get("request_id") or "") or None,
            assistant_profile=_optional_text(kwargs.get("assistant_profile")),
            role=_optional_text(kwargs.get("role")),
            skill=_optional_text(kwargs.get("skill")),
            skill_input=kwargs.get("skill_input"),
            scope=kwargs.get("scope"),
        )
        result = Agent(
            self,
            registry=kwargs.get("registry"),
            definitions_dir=_optional_text(kwargs.get("definitions_dir")),
            allowed_skills=kwargs.get("allowed_skills"),
            allowed_tools=kwargs.get("allowed_tools"),
        ).run(
            request,
            max_steps=max_steps,
            budget=kwargs.get("budget"),
            forced_intent=forced_intent,
            forced_format=forced_format,
            forced_tier=forced_tier,
            forced_model=forced_model,
        )
        payload = result.as_prompt_payload()
        if result.status != "completed":
            payload["status"] = result.status
        self._usage = {
            "input_tokens": payload["usage"].get("input_tokens", 0),
            "output_tokens": payload["usage"].get("output_tokens", 0),
            "total_tokens": payload["usage"].get("total_tokens", 0),
            "total_cost": payload["usage"].get("total_cost"),
            "steps": list(payload["usage"].get("steps") or []),
        }
        self._memory = {
            "history": list(payload["memory"]["history"]),
            "state": dict(payload["memory"]["state"]),
        }
        return payload
