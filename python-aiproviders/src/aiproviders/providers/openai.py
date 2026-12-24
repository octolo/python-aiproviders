from typing import Any

from . import AIProviderBase
from .openai_compat import OpenAICompatMixin


class OpenAIProvider(OpenAICompatMixin, AIProviderBase):
    name = "openai"
    display_name = "OpenAI"
    description = "OpenAI is a provider of AI services."
    required_packages = ["openai"]
    config_keys = ["API_KEY", "MODEL_LIGHT", "MODEL_BALANCED", "MODEL_HEAVY"]
    config_prefix = "OPENAI"
    model_ids = ["gpt-4.1", "gpt-4.1-mini"]
    model_tiers = {
        "light": "gpt-4.1-mini",
        "balanced": "gpt-4.1",
        "heavy": "gpt-4.1",
    }
    _default_model_fallback = "gpt-4.1"

    def _preferred_model(self, models: list[dict[str, Any]]) -> str:
        ids = {str(item.get("id", "")) for item in models}
        for candidate in self.model_ids:
            if candidate in ids:
                return candidate
        return ""
