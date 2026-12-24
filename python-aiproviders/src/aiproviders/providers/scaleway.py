from datetime import datetime
from typing import Any

from . import AIProviderBase
from .openai_compat import OpenAICompatMixin


class ScalewayProvider(OpenAICompatMixin, AIProviderBase):
    name = "scaleway"
    display_name = "Scaleway"
    description = "Scaleway is a provider of AI services."
    required_packages = ["openai"]
    config_keys = [
        "API_SECRET_KEY",
        "BASE_URL",
        "MODEL_LIGHT",
        "MODEL_BALANCED",
        "MODEL_HEAVY",
    ]
    config_defaults = {
        "BASE_URL": "https://api.scaleway.ai/v1",
    }
    model_ids = [
        "deepseek-r1-distill-llama-70b",
        "llama-3.3-70b-instruct",
        "mistral-nemo-instruct-2407",
        "llama-3.1-8b-instruct",
        "pixtral-12b-2409",
        "gemma-3-27b-it",
        "bge-multilingual-gemma2",
        "qwen3-235b-a22b-instruct-2507",
        "mistral-small-3.2-24b-instruct-2506",
        "qwen3-coder-30b-a3b-instruct",
        "gpt-oss-120b",
        "voxtral-small-24b-2507",
        "whisper-large-v3",
        "qwen3-embedding-8b",
        "holo2-30b-a3b",
        "devstral-2-123b-instruct-2512",
    ]
    fields_associations = {
        "id": "id",
        "object": "object",
        "owner": "owned_by",
        "created_at": "created",
    }

    model_tiers = {
        "light": "llama-3.1-8b-instruct",
        "balanced": "mistral-small-3.2-24b-instruct-2506",
        "heavy": "qwen3-235b-a22b-instruct-2507",
    }
    _default_model_fallback = "mistral-small-3.2-24b-instruct-2506"

    def _preferred_model(self, models: list[dict[str, Any]]) -> str:
        def model_id(item: dict[str, Any]) -> str:
            return str(item.get("id", item.get("name", "")))

        match = next(
            (
                item
                for item in models
                if "mistral" in model_id(item).lower()
                and "small" in model_id(item).lower()
            ),
            next(
                (item for item in models if "mistral" in model_id(item).lower()), None
            ),
        )
        return model_id(match) if match else ""

    def get_normalize_default(self, data: dict[str, Any]) -> str:
        """Return '*' if model is the default, else ''."""
        model_id = data.get("id", data.get("name", "")) or ""
        return "*" if model_id and model_id == self.default_model else ""

    def get_normalize_created_at(self, data: dict[str, Any]) -> str:
        """Transform Unix timestamp to readable date."""
        ts = data.get("created") or data.get("created_at")
        if ts is None:
            return ""
        try:
            return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M:%S")
        except (ValueError, OSError, TypeError):
            return str(ts)
