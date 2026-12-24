from typing import Any

from . import AIProviderBase
from .openai_compat import OpenAICompatMixin


class MistralProvider(OpenAICompatMixin, AIProviderBase):
    name = "mistral"
    display_name = "Mistral"
    description = "Mistral is a provider of AI services."
    required_packages = ["openai"]
    config_keys = [
        "API_KEY",
        "BASE_URL",
        "MODEL_LIGHT",
        "MODEL_BALANCED",
        "MODEL_HEAVY",
    ]
    config_prefix = "MISTRAL"
    config_defaults = {
        "BASE_URL": "https://api.mistral.ai/v1",
    }
    model_ids = ["mistral-small-latest", "mistral-large-latest"]
    model_tiers = {
        "light": "mistral-small-latest",
        "balanced": "mistral-small-latest",
        "heavy": "mistral-large-latest",
    }
    _default_model_fallback = "mistral-small-latest"

    def _preferred_model(self, models: list[dict[str, Any]]) -> str:
        ids = {str(item.get("id", "")) for item in models}
        for candidate in self.model_ids:
            if candidate in ids:
                return candidate
        return ""
