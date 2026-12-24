import time

import pytest
from aiproviders.exceptions import ProviderTimeoutError, UnsupportedCapabilityError
from aiproviders.pricing import estimate_cost, lookup_price
from aiproviders.providers.llama import LlamaProvider
from aiproviders.providers.openai import OpenAIProvider
from aiproviders.routing import Route, Router, RoutingPolicy


def test_provider_submodule_is_not_shadowed_by_the_openai_sdk():
    import aiproviders.providers as pkg
    from aiproviders.providers.openai import OpenAIProvider as Imported

    assert pkg.openai.OpenAIProvider is Imported


def test_optional_model_keys_are_configurable_and_not_required(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    provider = OpenAIProvider()
    provider.configure({"API_KEY": "sk-test", "MODEL_LIGHT": "custom-mini"})
    monkeypatch.setattr(
        provider, "get_models", lambda **kwargs: [{"id": "custom-mini"}]
    )

    assert "MODEL_LIGHT" in provider.config_keys
    assert provider.model_for("light") == "custom-mini"
    assert provider.is_config_ready()
    assert "MODEL_LIGHT" not in provider.get_missing_config_keys()


def test_model_spec_exposes_capabilities_and_price():
    provider = OpenAIProvider()
    provider._models_cache = [{"id": "gpt-4.1"}, {"id": "gpt-4.1-mini"}]
    spec = provider.get_model_spec("gpt-4.1-mini")

    assert spec.provider_id == "openai"
    assert "structured_json" in spec.capabilities
    assert spec.available is True
    assert spec.price["currency"] == "USD"
    assert lookup_price("openai", "missing-model") is None


def test_estimated_cost_stays_unknown_without_a_price():
    unknown = estimate_cost(
        "openai",
        "unknown-model",
        {"input_tokens": 10, "output_tokens": 5, "total_cost": None},
    )
    estimated = estimate_cost(
        "openai",
        "gpt-4.1-mini",
        {"input_tokens": 1_000_000, "output_tokens": 0, "total_cost": None},
    )

    assert unknown["total_cost"] is None
    assert unknown["cost_status"] == "unknown"
    assert estimated["cost_status"] == "estimated"
    assert estimated["total_cost"] == 0.4


def test_catalog_ttl_relists_after_expiry(monkeypatch):
    provider = OpenAIProvider()
    calls = {"count": 0}

    def fake_models(**kwargs):
        calls["count"] += 1
        return [{"id": "gpt-4.1"}]

    monkeypatch.setattr(provider, "get_models", fake_models)
    provider.model_for("balanced")
    provider.model_for("light")
    assert calls["count"] == 1

    provider._models_cache_expires = time.monotonic() - 1
    provider.model_for("balanced")
    assert calls["count"] == 2


def test_failed_listing_keeps_the_previous_catalog(monkeypatch):
    provider = OpenAIProvider()
    provider._models_cache = [{"id": "gpt-4.1"}]
    provider._models_cache_expires = time.monotonic() - 1

    def boom(**kwargs):
        raise RuntimeError("listing down")

    monkeypatch.setattr(provider, "get_models", boom)
    assert provider.model_for("balanced") == "gpt-4.1"
    assert provider._models_list_error == "listing down"


def test_non_chat_models_are_excluded_from_the_catalog(monkeypatch):
    provider = OpenAIProvider()
    monkeypatch.setattr(
        provider,
        "get_models",
        lambda **kwargs: [
            {"id": "gpt-4.1"},
            {"id": "text-embedding-3-small"},
            {"id": "whisper-1"},
        ],
    )
    ids = {item["id"] for item in provider._resolved_models()}
    assert ids == {"gpt-4.1"}


def test_router_uses_model_capabilities():
    provider = OpenAIProvider()
    provider.name = "plain"
    provider._models_cache = [{"id": "gpt-4.1"}]

    def only_chat(model_id=None):
        spec = OpenAIProvider.get_model_spec(provider, model_id)
        spec.capabilities = frozenset({"chat"})
        return spec

    provider.get_model_spec = only_chat  # type: ignore[method-assign]
    policy = RoutingPolicy(
        routes={"planner": Route(requires=frozenset({"structured_json"}))}
    )
    with pytest.raises(UnsupportedCapabilityError):
        Router([provider], policy).dispatch({"type": "planner", "instruction": "hi"})


def test_llama_selects_the_heavy_gguf_when_it_is_present(tmp_path):
    provider = LlamaProvider()
    light = tmp_path / "SmolLM2-135M-Instruct-Q4_K_M.gguf"
    heavy = tmp_path / "Qwen3-0.6B-Q4_K_M.gguf"
    light.write_bytes(b"GGUF")
    heavy.write_bytes(b"GGUF")
    provider.configure({"MODELS_DIR": str(tmp_path), "MODEL_PATH": str(light)})

    assert provider.model_for("light") == "SmolLM2-135M-Instruct"
    assert provider.model_for("heavy") == "Qwen3-0.6B"
    spec = provider.get_model_spec("Qwen3-0.6B")
    assert spec.available is True
    assert spec.context_window == 4096


def test_max_steps_returns_partial_traces(monkeypatch):
    provider = OpenAIProvider()

    def fake_run(payload):
        return {
            "content": "again",
            "result": "again",
            "next": f"step-{payload.get('instruction')}",
        }

    monkeypatch.setattr(provider, "_run_llm_provider_impl", fake_run)
    result = provider.prompt("start", intent="chat", max_steps=2)

    assert result["status"] == "max_steps"
    assert len(result["steps"]) == 2
    assert result["traces"]


def test_deadline_stops_the_run(monkeypatch):
    provider = OpenAIProvider()

    def fake_run(payload):
        time.sleep(0.02)
        return {"content": "ok", "result": "ok", "next": "again"}

    monkeypatch.setattr(provider, "_run_llm_provider_impl", fake_run)
    with pytest.raises(ProviderTimeoutError, match="deadline"):
        provider.prompt("hello", intent="chat", budget={"deadline_seconds": 0.01})


def test_tool_times_out():
    provider = OpenAIProvider()

    def slow(instruction):
        time.sleep(0.2)
        return {"result": instruction}

    provider.register_tool("slow", slow, timeout_seconds=0.01)
    with pytest.raises(ProviderTimeoutError, match="timed out"):
        provider.run_tool("slow", "wait")


def test_fallback_does_not_write_providerkit_prompt_cache(monkeypatch):
    from aiproviders.helpers import prompt

    provider = OpenAIProvider()
    provider._service_results_cache = {}

    def fake_run(payload):
        if payload["type"] == "planner":
            return {"intent": "chat", "format": "json", "confidence": 1.0}
        return {"content": "ok", "result": "ok"}

    monkeypatch.setattr(provider, "run_llm_provider", fake_run)
    monkeypatch.setattr(
        "aiproviders.fallback.get_providers",
        lambda **kwargs: [provider],
    )
    results = prompt("hello", first=True)
    assert results[0]["result"]["result"]["content"] == "ok"
    assert "prompt" not in provider._service_results_cache


def test_tool_rejects_invalid_arguments():
    provider = OpenAIProvider()
    provider.register_tool(
        "lookup",
        lambda instruction, query: {"result": query},
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    )
    with pytest.raises(Exception):
        provider.run_tool("lookup", "find", arguments={"query": 12})
