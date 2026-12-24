from typing import Any

from . import AIProviderBase
from .openai_compat import OpenAICompatMixin


class GrokProvider(OpenAICompatMixin, AIProviderBase):
    name = "grok"
    display_name = "Grok"
    description = "Grok is a provider of AI services."
    required_packages = ["openai"]
    config_keys = [
        "API_KEY",
        "BASE_URL",
        "MODEL_LIGHT",
        "MODEL_BALANCED",
        "MODEL_HEAVY",
    ]
    config_prefix = "GROK"
    config_defaults = {
        "BASE_URL": "https://api.x.ai/v1",
    }
    model_ids = ["grok-4", "grok-3"]
    model_tiers = {
        "light": "grok-3",
        "balanced": "grok-4",
        "heavy": "grok-4",
    }
    _default_model_fallback = "grok-4"

    def _preferred_model(self, models: list[dict[str, Any]]) -> str:
        ids = {str(item.get("id", "")) for item in models}
        for candidate in self.model_ids:
            if candidate in ids:
                return candidate
        return ""
