"""Shared OpenAI-compatible chat, models, and structured-output helpers."""

from __future__ import annotations

from typing import Any

from .chat import StructuredChatMixin
from .http import HTTP_TIMEOUT_SECONDS
from .http import validate_http_url as validate_provider_url


def validate_http_url(url: str) -> str:
    try:
        return validate_provider_url(url)
    except ValueError as exc:
        raise ValueError(f"Invalid provider BASE_URL: {url}") from exc


class OpenAICompatMixin(StructuredChatMixin):
    """Chat-completions path used by OpenAI-compatible providers."""

    def _base_url(self) -> str | None:
        if "BASE_URL" not in getattr(self, "config_keys", []):
            return None
        value = self._get_config_or_env("BASE_URL")
        if not value:
            return None
        return validate_http_url(str(value))

    @property
    def client(self) -> Any:
        cached = getattr(self, "_openai_client", None)
        if cached is not None:
            return cached
        from openai import OpenAI

        kwargs: dict[str, Any] = {
            "api_key": self._api_key(),
            "timeout": HTTP_TIMEOUT_SECONDS,
        }
        base_url = self._base_url()
        if base_url:
            kwargs["base_url"] = base_url
        client = OpenAI(**kwargs)
        self._openai_client = client
        return client

    def get_models(self, **kwargs: Any) -> list[dict[str, Any]]:
        models: list[dict[str, Any]] = []
        for item in self.client.models.list():
            models.append(
                {
                    "id": getattr(item, "id", ""),
                    "object": getattr(item, "object", "model"),
                    "owned_by": getattr(item, "owned_by", "")
                    or getattr(self, "name", ""),
                    "created": getattr(item, "created", None),
                }
            )
        self._models_cache = models
        return models

    def _complete_chat(
        self,
        messages: list[dict[str, str]],
        *,
        json_schema: dict[str, Any] | None = None,
        schema_name: str = "Response",
    ) -> tuple[str, dict[str, Any] | None]:
        create_kw: dict[str, Any] = {
            "model": self.active_model,
            "messages": messages,
            "temperature": 0.0,
        }
        if json_schema:
            create_kw["response_format"] = self._wrap_schema(json_schema, schema_name)
        response = self.client.chat.completions.create(**create_kw)
        content = response.choices[0].message.content or ""
        usage = None
        if hasattr(response, "usage") and response.usage:
            raw = response.usage
            usage = {
                "input_tokens": getattr(raw, "prompt_tokens", 0) or 0,
                "output_tokens": getattr(raw, "completion_tokens", 0) or 0,
                "total_tokens": getattr(raw, "total_tokens", 0) or 0,
                "total_cost": 0.0,
            }
        return content, usage
