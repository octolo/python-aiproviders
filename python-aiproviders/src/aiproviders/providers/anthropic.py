from typing import Any

from . import AIProviderBase
from .chat import StructuredChatMixin
from .http import HTTP_TIMEOUT_SECONDS, http_timeout, request_json

ANTHROPIC_API_URL = "https://api.anthropic.com/v1"
ANTHROPIC_VERSION = "2023-06-01"


class AnthropicProvider(StructuredChatMixin, AIProviderBase):
    name = "anthropic"
    display_name = "Anthropic"
    description = "Anthropic is a provider of AI services."
    required_packages: list[str] = []
    config_keys = ["API_KEY", "MODEL_LIGHT", "MODEL_BALANCED", "MODEL_HEAVY"]
    config_prefix = "ANTHROPIC"
    model_ids = ["claude-sonnet-4-5", "claude-3-5-sonnet-latest"]
    model_tiers = {
        "light": "claude-sonnet-4-5",
        "balanced": "claude-sonnet-4-5",
        "heavy": "claude-sonnet-4-5",
    }
    _default_model_fallback = "claude-sonnet-4-5"

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self._api_key(),
            "anthropic-version": ANTHROPIC_VERSION,
            "content-type": "application/json",
        }

    def get_models(self, **kwargs: Any) -> list[dict[str, Any]]:
        payload = request_json(
            f"{ANTHROPIC_API_URL}/models",
            headers=self._headers(),
            timeout=http_timeout(HTTP_TIMEOUT_SECONDS),
        )
        models = []
        for item in payload.get("data", []):
            models.append(
                {
                    "id": item.get("id", ""),
                    "object": item.get("type", "model"),
                    "owned_by": "anthropic",
                    "created": item.get("created_at"),
                }
            )
        self._models_cache = models
        return models

    def _preferred_model(self, models: list[dict[str, Any]]) -> str:
        ids = {str(item.get("id", "")) for item in models}
        for candidate in self.model_ids:
            if candidate in ids:
                return candidate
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
        system_parts = [
            item["content"] for item in messages if item.get("role") == "system"
        ]
        chat_messages = [
            {
                "role": "assistant" if item.get("role") == "assistant" else "user",
                "content": item.get("content", ""),
            }
            for item in messages
            if item.get("role") != "system"
        ]
        body: dict[str, Any] = {
            "model": self._resolve_model(model),
            "max_tokens": 4096 if max_output_tokens is None else max_output_tokens,
            "temperature": 0.0,
            "messages": chat_messages or [{"role": "user", "content": ""}],
        }
        if system_parts:
            body["system"] = "\n".join(system_parts)
        if json_schema:
            body["output_config"] = {
                "format": {
                    "type": "json_schema",
                    "schema": json_schema,
                }
            }
        payload = request_json(
            f"{ANTHROPIC_API_URL}/messages",
            method="POST",
            headers=self._headers(),
            payload=body,
            timeout=http_timeout(HTTP_TIMEOUT_SECONDS),
        )
        content = ""
        for block in payload.get("content", []):
            if block.get("type") == "text":
                content += block.get("text", "")
        usage_raw = payload.get("usage") or {}
        usage = {
            "input_tokens": usage_raw.get("input_tokens", 0) or 0,
            "output_tokens": usage_raw.get("output_tokens", 0) or 0,
            "total_tokens": (usage_raw.get("input_tokens", 0) or 0)
            + (usage_raw.get("output_tokens", 0) or 0),
            "total_cost": None,
        }
        return content, usage
