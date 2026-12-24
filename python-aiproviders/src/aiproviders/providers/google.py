from typing import Any
from urllib.parse import quote

from . import AIProviderBase
from .chat import StructuredChatMixin
from .http import HTTP_TIMEOUT_SECONDS, http_timeout, request_json

GOOGLE_API_URL = "https://generativelanguage.googleapis.com/v1beta"


class GoogleProvider(StructuredChatMixin, AIProviderBase):
    name = "google"
    display_name = "Google"
    description = "Google is a provider of AI services."
    required_packages: list[str] = []
    config_keys = ["API_KEY", "MODEL_LIGHT", "MODEL_BALANCED", "MODEL_HEAVY"]
    config_prefix = "GOOGLE"
    model_ids = ["gemini-2.5-flash", "gemini-2.0-flash"]
    model_tiers = {
        "light": "gemini-2.5-flash",
        "balanced": "gemini-2.5-flash",
        "heavy": "gemini-2.5-flash",
    }
    _default_model_fallback = "gemini-2.5-flash"

    def _headers(self) -> dict[str, str]:
        return {
            "x-goog-api-key": self._api_key(),
            "content-type": "application/json",
        }

    def _model_id(self, value: str) -> str:
        return value.removeprefix("models/")

    def get_models(self, **kwargs: Any) -> list[dict[str, Any]]:
        payload = request_json(
            f"{GOOGLE_API_URL}/models",
            headers=self._headers(),
            timeout=http_timeout(HTTP_TIMEOUT_SECONDS),
        )
        models = []
        for item in payload.get("models", []):
            methods = item.get("supportedGenerationMethods") or []
            if methods and "generateContent" not in methods:
                continue
            model_id = self._model_id(str(item.get("name", "")))
            models.append(
                {
                    "id": model_id,
                    "object": "model",
                    "owned_by": "google",
                    "created": None,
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
            {"text": item["content"]}
            for item in messages
            if item.get("role") == "system"
        ]
        contents = []
        for item in messages:
            if item.get("role") == "system":
                continue
            role = "model" if item.get("role") == "assistant" else "user"
            contents.append(
                {"role": role, "parts": [{"text": item.get("content", "")}]}
            )
        generation: dict[str, Any] = {"temperature": 0.0}
        if max_output_tokens:
            generation["maxOutputTokens"] = max_output_tokens
        if json_schema:
            generation["responseMimeType"] = "application/json"
        body: dict[str, Any] = {
            "contents": contents or [{"role": "user", "parts": [{"text": ""}]}],
            "generationConfig": generation,
        }
        if system_parts:
            body["systemInstruction"] = {"parts": system_parts}
        model_id = quote(self._model_id(self._resolve_model(model)), safe="")
        payload = request_json(
            f"{GOOGLE_API_URL}/models/{model_id}:generateContent",
            method="POST",
            headers=self._headers(),
            payload=body,
            timeout=http_timeout(HTTP_TIMEOUT_SECONDS),
        )
        content = ""
        candidates = payload.get("candidates") or []
        if candidates:
            parts = candidates[0].get("content", {}).get("parts") or []
            content = "".join(part.get("text", "") for part in parts)
        usage_raw = payload.get("usageMetadata") or {}
        usage = {
            "input_tokens": usage_raw.get("promptTokenCount", 0) or 0,
            "output_tokens": usage_raw.get("candidatesTokenCount", 0) or 0,
            "total_tokens": usage_raw.get("totalTokenCount", 0) or 0,
            "total_cost": None,
        }
        return content, usage
