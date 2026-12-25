"""Shared planner, classify, generate, and structured chat helpers."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

from aiproviders.contracts import LLMRequest, LLMResponse, ModelSpec
from aiproviders.exceptions import (
    BudgetExceededError,
    InvalidStructuredResponseError,
    NoTokenError,
    PolicyDeniedError,
    StructuredOutputError,
    StructuredParseError,
)
from aiproviders.policy import provider_supports_output_limit
from aiproviders.pricing import estimate_cost, lookup_price
from aiproviders.runtime import current_execution_context
from aiproviders.schema import validate_json_schema
from aiproviders.summarization import estimate_tokens

_PLACEHOLDER = re.compile(r"\{\{([A-Za-z0-9_]+)\}\}")
MODEL_TIERS = ("light", "balanced", "heavy")
_LIGHT_INTENTS = {"planner", "classify", "skill_selector"}
_ACTIVE_TIER: ContextVar[str | None] = ContextVar(
    "aiproviders_active_tier", default=None
)
_ACTIVE_MODEL: ContextVar[str | None] = ContextVar(
    "aiproviders_active_model", default=None
)
MODELS_CACHE_TTL_SECONDS = 300
_NON_CHAT_MARKERS = ("embed", "whisper", "tts", "audio", "moderation")


@contextmanager
def override_active_model(model: str | None) -> Iterator[None]:
    token = _ACTIVE_MODEL.set(model or None)
    try:
        yield
    finally:
        _ACTIVE_MODEL.reset(token)


def _is_missing(value: Any) -> bool:
    return value is None or value in ([], {}, "")


def _format_placeholder_value(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _interpolate_line(line: str, values: dict[str, Any]) -> str:
    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values or _is_missing(values[key]):
            return match.group(0)
        return _format_placeholder_value(values[key])

    return _PLACEHOLDER.sub(replace, line)


def _is_chat_model(item: dict[str, Any]) -> bool:
    model_id = str(item.get("id", item.get("name", ""))).lower()
    return not any(marker in model_id for marker in _NON_CHAT_MARKERS)


def _normalize_labels(labels: Any) -> list[str]:
    if not isinstance(labels, (list, tuple)):
        raise ValueError("Classify labels must be a non-empty list of distinct names")
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in labels:
        label = str(raw).strip()
        if not label:
            raise ValueError(
                "Classify labels must be a non-empty list of distinct names"
            )
        if label in seen:
            raise ValueError(
                "Classify labels must be a non-empty list of distinct names"
            )
        seen.add(label)
        normalized.append(label)
    if not normalized:
        raise ValueError("Classify labels must be a non-empty list of distinct names")
    return normalized


def _skill_output_schema() -> dict[str, Any] | None:
    context = current_execution_context()
    schema = getattr(context, "skill_output_schema", None) if context else None
    return schema if isinstance(schema, dict) and schema else None


def _render_template(template: str, values: dict[str, Any]) -> str:
    """Interpolate original template placeholders in a single pass."""
    rendered: list[str] = []
    for line in template.splitlines():
        missing = [
            match.group(1)
            for match in _PLACEHOLDER.finditer(line)
            if match.group(1) not in values or _is_missing(values[match.group(1)])
        ]
        current = line
        if missing:
            for key in missing:
                current = current.replace(f"{{{{{key}}}}}", "")
            remainder = current.strip()
            if not remainder or remainder.endswith(":"):
                continue
        rendered.append(_interpolate_line(current, values))
    while rendered and rendered[0] == "":
        rendered.pop(0)
    while rendered and rendered[-1] == "":
        rendered.pop()
    return "\n".join(rendered)


class StructuredChatMixin:
    """Prompt rendering and JSON parsing used by every implemented provider."""

    _default_model_fallback = ""
    model_ids: list[str] = []
    model_tiers: dict[str, str] = {}
    _models_list_error: str | None = None

    if TYPE_CHECKING:
        config_keys: list[str]
        name: str

        @property
        def available_intents(self) -> list[str]: ...

        @property
        def available_formats(self) -> list[str]: ...

        def _get_config_or_env(self, key: str) -> Any: ...

        def get_models(self, **kwargs: Any) -> list[dict[str, Any]]: ...

        def get_action_template(
            self, action_name: str, output_type: str = "json"
        ) -> dict[str, str]: ...

        def get_combined_schema(
            self, action: str, output_type: str
        ) -> dict[str, Any]: ...

        def get_schema(self, schema_name: str) -> dict[str, Any]: ...

    def _api_key(self) -> str:
        key_name = (
            "API_SECRET_KEY"
            if "API_SECRET_KEY" in getattr(self, "config_keys", [])
            else "API_KEY"
        )
        value = self._get_config_or_env(key_name)
        if not value:
            raise NoTokenError(
                f"Missing {key_name} for provider {getattr(self, 'name', '')}"
            )
        return str(value)

    def _resolved_models(self) -> list[dict[str, Any]]:
        cached = getattr(self, "_models_cache", None)
        expires = getattr(self, "_models_cache_expires", None)
        if isinstance(cached, list) and cached:
            if expires is None or time.monotonic() < float(expires):
                return cached
        service_cached = (
            getattr(self, "_service_results_cache", {})
            .get("get_models", {})
            .get("result")
        )
        if isinstance(service_cached, list) and service_cached:
            return self._remember_models(service_cached)
        try:
            listed = self.get_models()
        except Exception as exc:  # noqa: BLE001
            self._models_list_error = str(exc)
            if isinstance(cached, list) and cached:
                return cached
            listed = [{"id": model_id, "name": model_id} for model_id in self.model_ids]
            self._models_catalog_kind = "configured"
            return listed
        return self._remember_models(listed)

    def _remember_models(self, models: list[dict[str, Any]]) -> list[dict[str, Any]]:
        chat_models = [item for item in models if _is_chat_model(item)]
        stored = chat_models or list(models)
        self._models_cache = stored
        self._models_cache_expires = time.monotonic() + MODELS_CACHE_TTL_SECONDS
        self._models_list_error = None
        self._models_catalog_kind = "discovered"
        return stored

    @property
    def default_model(self) -> str:
        return self.model_for("balanced")

    @property
    def active_model(self) -> str:
        override = _ACTIVE_MODEL.get()
        if override:
            return override
        tier = _ACTIVE_TIER.get() or "balanced"
        return self.model_for(str(tier))

    def capabilities(self) -> frozenset[str]:
        """Return the capabilities this provider can actually honor."""
        capabilities = {"chat"}
        if "json" in self.available_formats:
            capabilities.add("structured_json")
        return frozenset(capabilities)

    supports_output_limit = True

    def get_model_spec(self, model_id: str | None = None) -> ModelSpec:
        """Describe one model: tiers, capabilities, window, and optional price."""
        resolved = str(model_id or self.active_model or "")
        tiers = tuple(
            name
            for name, mapped in self.get_model_tiers().items()
            if mapped == resolved
        )
        available_ids = {
            str(item.get("id", item.get("name", "")))
            for item in self._resolved_models()
            if item.get("id") or item.get("name")
        }
        return ModelSpec(
            provider_id=str(getattr(self, "name", "") or ""),
            model_id=resolved,
            tiers=tiers,
            capabilities=self.capabilities(),
            context_window=self.context_window_for(resolved),
            max_output_tokens=self.max_output_tokens_for(resolved),
            available=not available_ids or resolved in available_ids,
            price=lookup_price(str(getattr(self, "name", "") or ""), resolved),
        )

    def context_window_for(self, model_id: str) -> int | None:
        return None

    def max_output_tokens_for(self, model_id: str) -> int | None:
        return None

    def get_model_tiers(self) -> dict[str, str]:
        """Return the light/balanced/heavy mapping, including the legacy dict."""
        tiers = getattr(self, "model_tiers", None)
        if isinstance(tiers, dict) and tiers:
            return dict(tiers)
        legacy = getattr(self, "models", None)
        if isinstance(legacy, dict):
            return dict(legacy)
        return {}

    def model_for(self, tier: str = "balanced") -> str:
        """Return the model for *tier*, with an optional env override."""
        resolved = tier if tier in MODEL_TIERS else "balanced"
        override = self._get_config_or_env(f"MODEL_{resolved.upper()}")
        if override:
            return str(override)
        mapped = str(self.get_model_tiers().get(resolved) or "")
        models = self._resolved_models()
        available = {str(item.get("id", item.get("name", ""))) for item in models}
        if mapped and (not available or mapped in available):
            return mapped
        preferred = self._preferred_model(models)
        if preferred:
            return preferred
        if mapped:
            return mapped
        if self.model_ids:
            return self.model_ids[0]
        return self._default_model_fallback

    def _preferred_model(self, models: list[dict[str, Any]]) -> str:
        return ""

    def _complete_chat(
        self,
        messages: list[dict[str, str]],
        *,
        json_schema: dict[str, Any] | None = None,
        schema_name: str = "Response",
        model: str | None = None,
        max_output_tokens: int | None = None,
    ) -> tuple[str, dict[str, Any] | None]:
        raise NotImplementedError

    def _resolve_model(self, model: str | None) -> str:
        return str(model or "").strip() or self.active_model

    def complete(self, request: LLMRequest) -> LLMResponse:
        content, usage = self._complete_chat(
            request.messages,
            json_schema=request.schema,
            schema_name=request.schema_name,
            model=request.model,
            max_output_tokens=request.max_output_tokens,
        )
        return LLMResponse(
            content=content or "",
            provider=str(getattr(self, "name", "") or ""),
            model=self._resolve_model(request.model),
            usage=usage,
        )

    def _run_llm_provider_impl(self, payload: dict[str, Any]) -> dict[str, Any]:
        intent_type = payload.pop("type")
        requested = str(payload.pop("tier", "") or "").strip()
        requested_model = str(payload.pop("model", "") or "").strip()
        if requested and requested not in MODEL_TIERS:
            raise ValueError(
                f"Unknown tier: {requested}. Choices: {', '.join(MODEL_TIERS)}"
            )
        if requested_model:
            self._require_known_model(requested_model)
        tier = requested or ("light" if intent_type in _LIGHT_INTENTS else "balanced")
        token = _ACTIVE_TIER.set(tier)
        model_token = _ACTIVE_MODEL.set(requested_model or None)
        try:
            context = current_execution_context()
            if context is not None:
                context.last_tier = tier
                context.last_model = self.active_model
            if intent_type == "planner":
                return self._planner(**payload)
            if intent_type == "skill_selector":
                return self._skill_selector(**payload)
            if intent_type == "classify":
                return self._classify(**payload)
            if intent_type == "generate":
                return self._generate(**payload)
            return self._chat_completion_generic(intent_type, **payload)
        finally:
            _ACTIVE_MODEL.reset(model_token)
            _ACTIVE_TIER.reset(token)

    def _require_known_model(self, model_name: str) -> None:
        available = {
            str(item.get("id", item.get("name", "")))
            for item in self._resolved_models()
            if item.get("id") or item.get("name")
        }
        if available and model_name not in available:
            raise ValueError(f"Unknown model: {model_name}")

    def _render_messages(
        self, format_data: dict[str, str], values: dict[str, Any]
    ) -> list[dict[str, str]]:
        messages = []
        for role, template in format_data.items():
            content = _render_template(template, values)
            if content:
                messages.append({"role": role, "content": content})
        return messages

    def _wrap_schema(self, schema: dict[str, Any], name: str) -> dict[str, Any]:
        return {"type": "json_schema", "json_schema": {"name": name, "schema": schema}}

    def _chat_completion(
        self, name: str, schema_name: str | None = None, **kwargs: Any
    ) -> dict[str, Any]:
        fmt_name = kwargs.pop("output_type", "json")
        format_data = self.get_action_template(name, fmt_name)
        kwargs["output_type"] = fmt_name

        schema = None
        if fmt_name == "json":
            explicit = kwargs.pop("schema", None)
            if name not in _LIGHT_INTENTS:
                schema = (
                    _skill_output_schema()
                    or explicit
                    or self.get_combined_schema(name, fmt_name)
                )
            else:
                schema = explicit or self.get_combined_schema(name, fmt_name)

        from aiproviders.skills.compose import compose_messages

        messages = compose_messages(
            self._render_messages(format_data, kwargs),
            action_name=name,
        )
        self._check_rendered_budget(messages, schema)
        output_cap = self._budgeted_output_tokens()
        content, usage = self._complete_chat(
            messages,
            json_schema=schema,
            schema_name=schema_name or f"{name.title()}Response",
            model=self.active_model,
            max_output_tokens=output_cap,
        )
        self._note_output_overage(usage, output_cap)
        try:
            return self._parse_content(
                content,
                usage=usage,
                output_type=fmt_name,
                schema=schema,
            )
        except StructuredOutputError as exc:
            if usage and not getattr(exc, "usage", None):
                exc.usage = usage
            raise

    def _check_rendered_budget(
        self,
        messages: list[dict[str, str]],
        schema: dict[str, Any] | None,
    ) -> None:
        context = current_execution_context()
        if context is None:
            return
        estimated = sum(estimate_tokens(item.get("content") or "") for item in messages)
        if schema:
            estimated += estimate_tokens(str(schema))
        estimated += 16
        context.reserved_input_tokens = estimated
        max_tokens = context.budget.get("max_tokens")
        if max_tokens is not None:
            remaining = int(max_tokens) - int(
                context.aggregated_usage().get("total_tokens") or 0
            )
            if remaining <= 0 or remaining <= estimated:
                raise BudgetExceededError("Token budget exceeded")
        from aiproviders.providers import reserve_monetary_budget

        reserve_monetary_budget(self, estimated, model_id=self.active_model)

    def _budgeted_output_tokens(self) -> int | None:
        from aiproviders.providers import effective_output_limit

        context = current_execution_context()
        reserved = 0
        if context is not None:
            reserved = int(getattr(context, "reserved_input_tokens", 0) or 0)
        cap = effective_output_limit(
            self, context, reserved, model_id=self.active_model
        )
        strict = False
        if context is not None:
            strict = any(
                context.budget.get(key) is not None
                for key in ("max_tokens", "max_cost", "max_output_tokens")
            )
        if strict and not provider_supports_output_limit(self):
            raise PolicyDeniedError(
                "Provider cannot enforce the required output token limit"
            )
        if cap is not None and int(cap) <= 0:
            raise BudgetExceededError("Token budget exceeded")
        if context is not None:
            context.output_cap = None if cap is None else int(cap)
            if context.reservations:
                context.reservations[-1]["output_tokens"] = (
                    0 if cap is None else int(cap)
                )
        return None if cap is None else int(cap)

    def _note_output_overage(
        self, usage: dict[str, Any] | None, output_cap: int | None
    ) -> None:
        context = current_execution_context()
        if context is None or output_cap is None or not usage:
            return
        output_tokens = int(
            usage.get("output_tokens") or usage.get("completion_tokens") or 0
        )
        if output_tokens > int(output_cap):
            context.budget_exhausted = True

    def _parse_content(
        self,
        content: str,
        *,
        usage: dict[str, Any] | None = None,
        output_type: str = "json",
        schema: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if output_type == "json" and content:
            try:
                parsed = json.loads(content)
            except json.JSONDecodeError as exc:
                raise StructuredParseError(
                    f"Model output is not valid JSON: {exc.msg}"
                ) from exc
            if not isinstance(parsed, dict):
                raise InvalidStructuredResponseError(
                    "Structured JSON output must be an object"
                )
            validate_json_schema(parsed, schema)
            result = parsed
        else:
            result = {"content": content, "result": content, "format": output_type}
        if usage:
            result["usage"] = estimate_cost(
                str(getattr(self, "name", "") or ""),
                self.active_model,
                usage,
            )
        return result

    def _planner(self, **kwargs: Any) -> dict[str, Any]:
        intents = kwargs.get("intents", self.available_intents)
        formats = kwargs.get("formats", self.available_formats)
        schema_planner = self.get_schema("planner.schema")
        schema_planner["properties"]["intent"]["enum"] = list(intents or [])
        schema_planner["properties"]["format"]["enum"] = list(formats or [])
        payload = dict(kwargs)
        payload["output_type"] = "json"
        payload["intents"] = intents
        payload["formats"] = formats
        return self._chat_completion("planner", schema=schema_planner, **payload)

    def _skill_selector(self, **kwargs: Any) -> dict[str, Any]:
        payload = dict(kwargs)
        payload["output_type"] = "json"
        schema = self.get_schema("skill_selector.schema")
        return self._chat_completion(
            "skill_selector",
            schema=schema,
            schema_name="SkillSelectorResponse",
            **payload,
        )

    def _classify(self, **kwargs: Any) -> dict[str, Any]:
        labels = _normalize_labels(
            kwargs.get("labels", kwargs.get("intents", self.available_intents))
        )
        schema_classify = self.get_schema("classify.schema")
        schema_classify["properties"]["classify"]["enum"] = labels
        payload = dict(kwargs)
        payload["labels"] = labels
        payload["output_type"] = "json"
        result = self._chat_completion("classify", schema=schema_classify, **payload)
        label = str(result.get("classify", "")).strip()
        if label not in labels:
            raise ValueError(f"Invalid label: {label}")
        confidence = result.get("confidence")
        if confidence is None:
            result["confidence"] = 1.0
        elif isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
            raise ValueError("Classify confidence must be a number between 0 and 1")
        else:
            result["confidence"] = float(confidence)
        return result

    def _generate(self, **kwargs: Any) -> dict[str, Any]:
        output_type = kwargs.get("output_type", "json")
        schema = self.get_combined_schema("generate", output_type)
        return self._chat_completion(
            "generate",
            schema=schema,
            schema_name="GenerateResponse",
            **kwargs,
        )

    def _chat_completion_generic(
        self, intent_type: str, **kwargs: Any
    ) -> dict[str, Any]:
        output_type = kwargs.get("output_type", "json")
        schema = self.get_combined_schema(intent_type, output_type)
        return self._chat_completion(
            intent_type,
            schema=schema,
            schema_name=f"{intent_type.title()}Response",
            **kwargs,
        )
