"""Shared planner, classify, generate, and structured chat helpers."""

from __future__ import annotations

import json
import re
from typing import Any

from aiproviders.exceptions import NoTokenError

_PLACEHOLDER = re.compile(r"\{\{[A-Za-z0-9_]+\}\}")
MODEL_TIERS = ("light", "balanced", "heavy")
_LIGHT_INTENTS = {"planner", "classify"}


def _drop_unfilled_placeholders(content: str) -> str:
    """Remove a prompt line whose placeholder was never given a value."""
    kept = []
    for line in content.splitlines():
        if not _PLACEHOLDER.search(line):
            kept.append(line)
            continue
        remainder = _PLACEHOLDER.sub("", line).strip()
        if not remainder or remainder.endswith(":"):
            continue
        kept.append(remainder)
    return "\n".join(kept)


def _drop_empty_placeholder(content: str, token: str) -> str:
    """Remove a prompt line whose only value is missing."""
    kept = []
    for line in content.splitlines():
        if token not in line:
            kept.append(line)
            continue
        remainder = line.replace(token, "").strip()
        if remainder.endswith(":"):
            continue
        kept.append(remainder)
    return "\n".join(kept)


class StructuredChatMixin:
    """Prompt rendering and JSON parsing used by every implemented provider."""

    _default_model_fallback = ""
    model_ids: list[str] = []
    models: dict[str, str] = {}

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
        if isinstance(cached, list) and cached:
            return cached
        service_cached = (
            getattr(self, "_service_results_cache", {})
            .get("get_models", {})
            .get("result")
        )
        if isinstance(service_cached, list) and service_cached:
            return service_cached
        try:
            return self.get_models()
        except Exception:  # noqa: BLE001
            return [{"id": model_id, "name": model_id} for model_id in self.model_ids]

    @property
    def default_model(self) -> str:
        return self.model_for("balanced")

    @property
    def active_model(self) -> str:
        return self.model_for(str(getattr(self, "_active_tier", "") or "balanced"))

    def model_for(self, tier: str = "balanced") -> str:
        """Return the model for *tier*, with an optional env override."""
        resolved = tier if tier in MODEL_TIERS else "balanced"
        override = self._get_config_or_env(f"MODEL_{resolved.upper()}")
        if override:
            return str(override)
        mapped = str((self.models or {}).get(resolved) or "")
        available = {
            str(item.get("id", item.get("name", "")))
            for item in self._resolved_models()
        }
        if mapped and (not available or mapped in available):
            return mapped
        models = self._resolved_models()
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
    ) -> tuple[str, dict[str, Any] | None]:
        raise NotImplementedError

    def _run_llm_provider_impl(self, payload: dict[str, Any]) -> dict[str, Any]:
        intent_type = payload.pop("type")
        requested = str(payload.pop("tier", "") or "").strip()
        if requested and requested not in MODEL_TIERS:
            raise ValueError(
                f"Unknown tier: {requested}. Choices: {', '.join(MODEL_TIERS)}"
            )
        self._active_tier = requested or (
            "light" if intent_type in _LIGHT_INTENTS else "balanced"
        )
        try:
            if intent_type == "planner":
                return self._planner(**payload)
            if intent_type == "classify":
                return self._classify(**payload)
            if intent_type == "generate":
                return self._generate(**payload)
            return self._chat_completion_generic(intent_type, **payload)
        finally:
            self._active_tier = None

    def _render_messages(
        self, format_data: dict[str, str], values: dict[str, Any]
    ) -> list[dict[str, str]]:
        messages = []
        for role, template in format_data.items():
            content = template
            for key, val in values.items():
                token = f"{{{{{key}}}}}"
                if token not in content:
                    continue
                if val is None or val in ([], {}, ""):
                    content = _drop_empty_placeholder(content, token)
                elif isinstance(val, str):
                    content = content.replace(token, val)
                else:
                    content = content.replace(
                        token, json.dumps(val, ensure_ascii=False)
                    )
            content = _drop_unfilled_placeholders(content).strip()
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
        fmt_config = self.get_output_type(fmt_name)
        kwargs["output_type"] = fmt_name

        schema = None
        if fmt_name == "json":
            schema = kwargs.pop("schema", None) or self.get_combined_schema(
                name, fmt_name
            )

        messages = self._render_messages(format_data, kwargs)
        content, usage = self._complete_chat(
            messages,
            json_schema=schema,
            schema_name=schema_name or f"{name.title()}Response",
        )
        return self._parse_content(
            content, usage=usage, output_type=fmt_name, format_config=fmt_config
        )

    def _parse_content(
        self,
        content: str,
        *,
        usage: dict[str, Any] | None = None,
        output_type: str = "json",
        format_config: dict | None = None,
    ) -> dict[str, Any]:
        if output_type == "json" and content:
            try:
                parsed = json.loads(content)
                result = (
                    parsed
                    if isinstance(parsed, dict)
                    else {"result": parsed, "content": content}
                )
            except json.JSONDecodeError:
                result = {"content": content, "result": content}
        else:
            result = {"content": content, "result": content, "format": output_type}
        if usage:
            result["usage"] = usage
        return result

    def _planner(self, **kwargs: Any) -> dict[str, Any]:
        intents = kwargs.get("intents", self.available_intents)
        formats = kwargs.get("formats", self.available_formats)
        schema_planner = self.get_schema("planner.schema").copy()
        schema_planner["properties"]["intent"]["enum"] = intents
        schema_planner["properties"]["format"]["enum"] = formats
        result = self._chat_completion("planner", schema=schema_planner, **kwargs)
        result.setdefault("confidence", 1.0)
        return result

    def _classify(self, **kwargs: Any) -> dict[str, Any]:
        labels = kwargs.get("labels", kwargs.get("intents", self.available_intents))
        schema_classify = self.get_schema("classify.schema").copy()
        schema_classify["properties"]["classify"]["enum"] = labels
        result = self._chat_completion("classify", schema=schema_classify, **kwargs)
        label = str(result.get("classify", "")).strip()
        if label not in labels:
            raise ValueError(f"Invalid label: {label}")
        confidence = result.get("confidence")
        result["confidence"] = float(confidence) if confidence is not None else 1.0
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
