"""Amazon Bedrock provider using the Converse API."""

from __future__ import annotations

import json
import os
from typing import Any

from aiproviders.exceptions import NoTokenError

from . import AIProviderBase
from .chat import StructuredChatMixin

_UNSUPPORTED_SCHEMA_KEYS = {
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "minProperties",
    "maxProperties",
    "uniqueItems",
}


def _bedrock_schema(schema: Any) -> Any:
    """Keep the JSON Schema subset accepted by Bedrock structured output."""
    if isinstance(schema, list):
        return [_bedrock_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    cleaned = {
        key: _bedrock_schema(value)
        for key, value in schema.items()
        if key not in _UNSUPPORTED_SCHEMA_KEYS
    }
    if cleaned.get("type") == "object" or "properties" in cleaned:
        cleaned["additionalProperties"] = False
    return cleaned


class BedrockProvider(StructuredChatMixin, AIProviderBase):
    name = "bedrock"
    display_name = "AWS Bedrock"
    description = "Amazon Bedrock is a provider of AI services."
    required_packages = ["boto3"]
    config_keys = [
        "API_KEY",
        "REGION",
        "ACCESS_KEY_ID",
        "SECRET_ACCESS_KEY",
        "MODEL_LIGHT",
        "MODEL_BALANCED",
        "MODEL_HEAVY",
    ]
    config_prefix = "BEDROCK"
    config_defaults = {
        "REGION": "us-east-1",
    }
    model_ids = ["amazon.nova-micro-v1:0", "amazon.nova-lite-v1:0"]
    model_tiers = {
        "light": "amazon.nova-micro-v1:0",
        "balanced": "amazon.nova-micro-v1:0",
        "heavy": "amazon.nova-lite-v1:0",
    }
    _default_model_fallback = "amazon.nova-micro-v1:0"

    def _region(self) -> str:
        return str(self._get_config_or_env("REGION") or "us-east-1")

    def _api_key_value(self) -> str:
        return str(
            self._get_config_or_env("API_KEY")
            or os.getenv("AWS_BEARER_TOKEN_BEDROCK")
            or ""
        )

    def _access_key_id(self) -> str:
        return str(
            self._get_config_or_env("ACCESS_KEY_ID")
            or os.getenv("AWS_ACCESS_KEY_ID")
            or ""
        )

    def _secret_access_key(self) -> str:
        return str(
            self._get_config_or_env("SECRET_ACCESS_KEY")
            or os.getenv("AWS_SECRET_ACCESS_KEY")
            or ""
        )

    def _has_credentials(self) -> bool:
        if self._api_key_value():
            return True
        if self._access_key_id() and self._secret_access_key():
            return True
        return bool(os.getenv("AWS_PROFILE"))

    def is_config_ready(self, config: dict[str, Any] | None = None) -> bool:
        if config is not None:
            return bool(self._region()) and self._has_credentials()
        indexes = getattr(self, "get_config_indexes", None)
        use_index = getattr(self, "use_config_index", None)
        if not callable(indexes) or not callable(use_index):
            return bool(self._region()) and self._has_credentials()
        previous = getattr(self, "config_index", 1)
        try:
            for index in indexes():
                use_index(index)
                if bool(self._region()) and self._has_credentials():
                    return True
            return False
        finally:
            use_index(previous)

    def get_missing_config_keys(
        self, config: dict[str, Any] | None = None
    ) -> list[str]:
        if config is None and self.is_config_ready():
            return []
        missing: list[str] = []
        if not self._region():
            missing.append("REGION")
        if not self._has_credentials():
            missing.append("API_KEY")
        return missing

    def _preferred_model(self, models: list[dict[str, Any]]) -> str:
        ids = {str(item.get("id", "")) for item in models}
        for candidate in self.model_ids:
            if candidate in ids:
                return candidate
        return ""

    def _boto3(self) -> Any:
        try:
            import boto3
        except ImportError as exc:
            raise ImportError(
                "boto3 is not installed. Install it separately with: pip install boto3"
            ) from exc
        return boto3

    def _client_kwargs(self) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"region_name": self._region()}
        if self._api_key_value():
            return kwargs
        access_key = self._access_key_id()
        secret_key = self._secret_access_key()
        if access_key and secret_key:
            kwargs["aws_access_key_id"] = access_key
            kwargs["aws_secret_access_key"] = secret_key
            session_token = str(
                self._get_config_or_env("SESSION_TOKEN")
                or os.getenv("AWS_SESSION_TOKEN")
                or ""
            )
            if session_token:
                kwargs["aws_session_token"] = session_token
        return kwargs

    def _client_identity(self) -> tuple[str, ...]:
        return (
            self._region(),
            self._api_key_value(),
            self._access_key_id(),
            self._secret_access_key(),
            str(
                self._get_config_or_env("SESSION_TOKEN")
                or os.getenv("AWS_SESSION_TOKEN")
                or ""
            ),
            str(os.getenv("AWS_PROFILE") or ""),
        )

    def _bearer_session(self, api_key: str) -> Any:
        boto3 = self._boto3()
        import botocore.session
        from botocore.config import Config
        from botocore.tokens import FrozenAuthToken, TokenProviderChain

        class _StaticBedrockBearerTokenProvider:
            METHOD = "aiproviders-bedrock-bearer"

            def __init__(self, token: str) -> None:
                self._token = token

            def load_token(self, **kwargs: Any) -> Any:
                if kwargs.get("signing_name") != "bedrock":
                    return None
                return FrozenAuthToken(self._token)

        botocore_session = botocore.session.Session()
        botocore_session.register_component(
            "token_provider",
            TokenProviderChain(providers=[_StaticBedrockBearerTokenProvider(api_key)]),
        )
        return boto3.Session(botocore_session=botocore_session), Config(
            signature_version="bearer"
        )

    def _create_client(self, service: str) -> Any:
        api_key = self._api_key_value()
        if api_key:
            session, config = self._bearer_session(api_key)
            return session.client(
                service,
                region_name=self._region(),
                config=config,
            )
        return self._boto3().client(service, **self._client_kwargs())

    def _client(self, service: str) -> Any:
        identity = self._client_identity()
        cached = getattr(self, f"_{service}_client", None)
        cached_identity = getattr(self, f"_{service}_client_identity", None)
        if cached is not None and cached_identity == identity:
            return cached
        if not self._has_credentials():
            raise NoTokenError("Missing API_KEY for provider bedrock")
        client = self._create_client(service)
        setattr(self, f"_{service}_client", client)
        setattr(self, f"_{service}_client_identity", identity)
        return client

    def get_models(self, **kwargs: Any) -> list[dict[str, Any]]:
        payload = self._client("bedrock").list_foundation_models(
            byOutputModality="TEXT"
        )
        models = []
        for item in payload.get("modelSummaries", []):
            models.append(
                {
                    "id": item.get("modelId", ""),
                    "object": "model",
                    "owned_by": item.get("providerName", "") or "bedrock",
                    "created": None,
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
        model: str | None = None,
        max_output_tokens: int | None = None,
    ) -> tuple[str, dict[str, Any] | None]:
        system = [
            {"text": item["content"]}
            for item in messages
            if item.get("role") == "system" and item.get("content")
        ]
        converse_messages = []
        for item in messages:
            if item.get("role") == "system":
                continue
            role = "assistant" if item.get("role") == "assistant" else "user"
            converse_messages.append(
                {"role": role, "content": [{"text": item.get("content", "")}]}
            )
        request: dict[str, Any] = {
            "modelId": self._resolve_model(model),
            "messages": converse_messages
            or [{"role": "user", "content": [{"text": ""}]}],
            "inferenceConfig": {
                "temperature": 0.0,
                "maxTokens": 4096 if max_output_tokens is None else max_output_tokens,
            },
        }
        if system:
            request["system"] = system
        if json_schema:
            request["outputConfig"] = {
                "textFormat": {
                    "type": "json_schema",
                    "structure": {
                        "jsonSchema": {
                            "schema": json.dumps(_bedrock_schema(json_schema)),
                            "name": schema_name,
                        }
                    },
                }
            }
        payload = self._client("bedrock-runtime").converse(**request)
        content = ""
        blocks = payload.get("output", {}).get("message", {}).get("content") or []
        for block in blocks:
            content += block.get("text", "")
        usage_raw = payload.get("usage") or {}
        usage = {
            "input_tokens": usage_raw.get("inputTokens", 0) or 0,
            "output_tokens": usage_raw.get("outputTokens", 0) or 0,
            "total_tokens": usage_raw.get("totalTokens", 0) or 0,
            "total_cost": None,
        }
        return content, usage
