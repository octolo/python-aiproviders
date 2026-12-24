from typing import Any

from . import AIProviderBase
from .openai_compat import OpenAICompatMixin


class GroqProvider(OpenAICompatMixin, AIProviderBase):
    name = "groq"
    display_name = "Groq"
    description = "Groq is a provider of AI services."
    required_packages = ["openai"]
    config_keys = [
        "API_KEY",
        "BASE_URL",
        "MODEL_LIGHT",
        "MODEL_BALANCED",
        "MODEL_HEAVY",
    ]
    config_prefix = "GROQ"
    config_defaults = {
        "BASE_URL": "https://api.groq.com/openai/v1",
    }
    model_ids = ["openai/gpt-oss-120b", "llama-3.3-70b-versatile"]
    model_tiers = {
        "light": "llama-3.3-70b-versatile",
        "balanced": "openai/gpt-oss-120b",
        "heavy": "openai/gpt-oss-120b",
    }
    _default_model_fallback = "openai/gpt-oss-120b"

    def _preferred_model(self, models: list[dict[str, Any]]) -> str:
        ids = {str(item.get("id", "")) for item in models}
        for candidate in self.model_ids:
            if candidate in ids:
                return candidate
        return ""
