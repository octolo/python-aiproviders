from typing import Any

from . import AIProviderBase
from .openai_compat import OpenAICompatMixin


class DeepSeekProvider(OpenAICompatMixin, AIProviderBase):
    name = "deepseek"
    display_name = "DeepSeek"
    description = "DeepSeek is a provider of AI services."
    required_packages = ["openai"]
    config_keys = [
        "API_KEY",
        "BASE_URL",
        "MODEL_LIGHT",
        "MODEL_BALANCED",
        "MODEL_HEAVY",
    ]
    config_prefix = "DEEPSEEK"
    config_defaults = {
        "BASE_URL": "https://api.deepseek.com",
    }
    model_ids = ["deepseek-flash", "deepseek-v4-pro"]
    model_tiers = {
        "light": "deepseek-flash",
        "balanced": "deepseek-flash",
        "heavy": "deepseek-v4-pro",
    }
    _default_model_fallback = "deepseek-flash"

    def _preferred_model(self, models: list[dict[str, Any]]) -> str:
        ids = {str(item.get("id", "")) for item in models}
        for candidate in self.model_ids:
            if candidate in ids:
                return candidate
        return ""

    def _wrap_schema(self, schema: dict[str, Any], name: str) -> dict[str, Any]:
        # Chat Completions accepts json_object only; json_schema returns HTTP 400.
        return {"type": "json_object"}
