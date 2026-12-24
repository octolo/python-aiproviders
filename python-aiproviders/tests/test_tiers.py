import pytest
from aiproviders.providers.openai import OpenAIProvider
from aiproviders.providers.scaleway import ScalewayProvider


def test_providers_expose_default_model_tiers(monkeypatch):
    provider = OpenAIProvider()
    monkeypatch.setattr(
        provider,
        "get_models",
        lambda **kwargs: [
            {"id": "gpt-4.1"},
            {"id": "gpt-4.1-mini"},
        ],
    )

    assert provider.model_for("light") == "gpt-4.1-mini"
    assert provider.model_for("balanced") == "gpt-4.1"
    assert provider.model_for("heavy") == "gpt-4.1"
    assert provider.default_model == "gpt-4.1"


def test_model_tier_can_be_overridden_from_env(monkeypatch):
    provider = OpenAIProvider()
    monkeypatch.setattr(
        provider, "get_models", lambda **kwargs: [{"id": "gpt-4.1-mini"}]
    )
    monkeypatch.setenv("OPENAI_MODEL_LIGHT", "gpt-4.1-mini")

    assert provider.model_for("light") == "gpt-4.1-mini"


def test_planner_uses_the_light_model(monkeypatch):
    provider = OpenAIProvider()
    seen: list[str] = []

    def fake_complete(messages, **kwargs):
        seen.append(provider.active_model)
        return '{"intent": "chat", "format": "text", "confidence": 1.0}', None

    monkeypatch.setattr(
        provider,
        "get_models",
        lambda **kwargs: [
            {"id": "gpt-4.1"},
            {"id": "gpt-4.1-mini"},
        ],
    )
    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    provider.run_llm_provider({"type": "planner", "instruction": "1+1"})

    assert seen == ["gpt-4.1-mini"]


def test_extract_uses_the_balanced_model(monkeypatch):
    provider = ScalewayProvider()
    seen: list[str] = []

    def fake_complete(messages, **kwargs):
        seen.append(provider.active_model)
        return (
            '{"result": [{"kind": "person", "name": "Ada"}], '
            '"extracted": {"name": "Ada"}}',
            None,
        )

    monkeypatch.setattr(
        provider,
        "get_models",
        lambda **kwargs: [
            {"id": "llama-3.1-8b-instruct"},
            {"id": "mistral-small-3.2-24b-instruct-2506"},
            {"id": "qwen3-235b-a22b-instruct-2507"},
        ],
    )
    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    provider.run_llm_provider(
        {"type": "extract", "instruction": "extract", "output_type": "json"}
    )

    assert seen == ["mistral-small-3.2-24b-instruct-2506"]


def test_unknown_tier_is_rejected():
    provider = OpenAIProvider()
    with pytest.raises(ValueError, match="Unknown tier"):
        provider.run_llm_provider(
            {"type": "chat", "instruction": "hi", "tier": "turbo"}
        )
