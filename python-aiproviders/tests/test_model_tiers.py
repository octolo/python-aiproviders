import pytest
from aiproviders.providers.llama import LlamaProvider
from aiproviders.providers.openai import OpenAIProvider


def test_model_tiers_are_separate_from_discovered_models(monkeypatch):
    provider = OpenAIProvider()
    monkeypatch.setattr(
        provider,
        "get_models",
        lambda **kwargs: [{"id": "gpt-4.1"}, {"id": "gpt-4.1-mini"}],
    )

    assert provider.model_tiers["light"] == "gpt-4.1-mini"
    discovered = provider.models
    assert isinstance(discovered, list)
    assert {item["id"] for item in discovered} == {"gpt-4.1", "gpt-4.1-mini"}
    assert provider.get_model_tiers()["balanced"] == "gpt-4.1"


def test_legacy_models_dict_still_maps_tiers(monkeypatch):
    class LegacyOpenAIProvider(OpenAIProvider):
        model_tiers = {}
        models = {
            "light": "legacy-mini",
            "balanced": "legacy",
            "heavy": "legacy",
        }

    provider = LegacyOpenAIProvider()
    monkeypatch.setattr(
        provider,
        "get_models",
        lambda **kwargs: [{"id": "legacy-mini"}, {"id": "legacy"}],
    )
    assert provider.model_for("light") == "legacy-mini"


def test_llama_refuses_unsupported_json_chat(monkeypatch):
    provider = LlamaProvider()

    def fake_complete(messages, **kwargs):
        raise AssertionError("llama should refuse JSON chat before calling the engine")

    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    with pytest.raises(ValueError, match="not supported"):
        provider._chat_completion(
            "chat",
            instruction="hello",
            output_type="json",
        )


def test_llama_model_for_does_not_announce_an_unloaded_gguf(tmp_path):
    provider = LlamaProvider()
    loaded = tmp_path / "SmolLM2-135M-Instruct-Q4_K_M.gguf"
    loaded.write_bytes(b"GGUF")
    provider.configure(
        {
            "MODELS_DIR": str(tmp_path),
            "MODEL_PATH": str(loaded),
        }
    )

    assert provider.model_for("light") == "SmolLM2-135M-Instruct"
    assert provider.model_for("heavy") == "SmolLM2-135M-Instruct"
    assert provider.default_model == "SmolLM2-135M-Instruct"
