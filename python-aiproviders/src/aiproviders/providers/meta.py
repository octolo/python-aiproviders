from typing import Any

from . import AIProviderBase
from .openai_compat import OpenAICompatMixin


class MetaProvider(OpenAICompatMixin, AIProviderBase):
    name = "meta"
    display_name = "Meta"
    description = "Meta is a provider of AI services."
    required_packages = ["openai"]
    config_keys = [
        "API_KEY",
        "BASE_URL",
        "MODEL_LIGHT",
        "MODEL_BALANCED",
        "MODEL_HEAVY",
    ]
    config_prefix = "META"
    config_defaults = {
        "BASE_URL": "https://api.llama.com/compat/v1",
    }
    model_ids = ["Llama-3.3-8B-Instruct", "Llama-4-Scout-17B-16E-Instruct"]
    model_tiers = {
        "light": "Llama-3.3-8B-Instruct",
        "balanced": "Llama-3.3-8B-Instruct",
        "heavy": "Llama-4-Scout-17B-16E-Instruct",
    }
    _default_model_fallback = "Llama-3.3-8B-Instruct"

    def _preferred_model(self, models: list[dict[str, Any]]) -> str:
        ids = {str(item.get("id", "")) for item in models}
        for candidate in self.model_ids:
            if candidate in ids:
                return candidate
        return ""
