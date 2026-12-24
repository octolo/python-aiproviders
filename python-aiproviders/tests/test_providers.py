import json

import pytest
from aiproviders.helpers import get_ai_providers
from aiproviders.providers.anthropic import AnthropicProvider
from aiproviders.providers.bedrock import BedrockProvider
from aiproviders.providers.deepseek import DeepSeekProvider
from aiproviders.providers.google import GoogleProvider
from aiproviders.providers.grok import GrokProvider
from aiproviders.providers.groq import GroqProvider
from aiproviders.providers.openai import OpenAIProvider
from aiproviders.providers.openai_compat import validate_http_url
from aiproviders.providers.scaleway import ScalewayProvider


def test_discovers_implemented_providers():
    providers = get_ai_providers(format="python")
    names = sorted(provider.name for provider in providers)
    assert names == [
        "anthropic",
        "bedrock",
        "deepseek",
        "google",
        "grok",
        "groq",
        "llama",
        "meta",
        "mistral",
        "openai",
        "scaleway",
    ]


def test_validate_http_url_rejects_non_http_schemes():
    assert (
        validate_http_url("https://api.scaleway.ai/v1/") == "https://api.scaleway.ai/v1"
    )
    try:
        validate_http_url("file:///etc/passwd")
    except ValueError as exc:
        assert "Invalid provider BASE_URL" in str(exc)
    else:
        raise AssertionError("file URL should be rejected")


def test_groq_and_grok_default_models_and_base_urls(monkeypatch):
    groq = GroqProvider()
    grok = GrokProvider()

    def fail_models(**kwargs):
        raise RuntimeError("network down")

    monkeypatch.setattr(groq, "get_models", fail_models)
    monkeypatch.setattr(grok, "get_models", fail_models)
    monkeypatch.delenv("GROQ_BASE_URL", raising=False)
    monkeypatch.delenv("GROK_BASE_URL", raising=False)

    assert groq.default_model == "openai/gpt-oss-120b"
    assert grok.default_model == "grok-4"
    assert groq._base_url() == "https://api.groq.com/openai/v1"
    assert grok._base_url() == "https://api.x.ai/v1"


def test_deepseek_default_model_base_url_and_json_object(monkeypatch):
    provider = DeepSeekProvider()

    def fail_models(**kwargs):
        raise RuntimeError("network down")

    monkeypatch.setattr(provider, "get_models", fail_models)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)

    assert provider.default_model == "deepseek-flash"
    assert provider._base_url() == "https://api.deepseek.com"
    assert provider._wrap_schema({"type": "object"}, "Planner") == {
        "type": "json_object"
    }


def test_bedrock_complete_chat_reads_converse_text(monkeypatch):
    provider = BedrockProvider()
    provider._models_cache = [{"id": "amazon.nova-micro-v1:0"}]
    captured: dict[str, object] = {}

    class FakeRuntime:
        def converse(self, **kwargs):
            captured.update(kwargs)
            return {
                "output": {
                    "message": {
                        "content": [{"text": json.dumps({"intent": "chat"})}],
                    }
                },
                "usage": {"inputTokens": 3, "outputTokens": 2, "totalTokens": 5},
            }

    monkeypatch.setattr(provider, "_client", lambda service: FakeRuntime())
    content, usage = provider._complete_chat(
        [{"role": "system", "content": "plan"}, {"role": "user", "content": "hi"}],
        json_schema={
            "type": "object",
            "properties": {"intent": {"type": "string", "minLength": 1}},
            "additionalProperties": True,
        },
    )
    schema = json.loads(
        captured["outputConfig"]["textFormat"]["structure"]["jsonSchema"]["schema"]
    )
    assert json.loads(content)["intent"] == "chat"
    assert usage["total_tokens"] == 5
    assert captured["modelId"] == "amazon.nova-micro-v1:0"
    assert schema["additionalProperties"] is False
    assert "minLength" not in schema["properties"]["intent"]


def test_default_model_falls_back_when_listing_fails(monkeypatch):
    provider = ScalewayProvider()

    def fail_models(**kwargs):
        raise RuntimeError("network down")

    monkeypatch.setattr(provider, "get_models", fail_models)
    assert provider.default_model == "mistral-small-3.2-24b-instruct-2506"


def test_prompt_resets_usage_and_memory(monkeypatch):
    provider = ScalewayProvider()
    provider._usage["total_tokens"] = 99
    provider._memory["history"].append({"old": True})

    monkeypatch.setattr(
        provider,
        "plan",
        lambda *args, **kwargs: {"intent": "chat", "format": "text", "confidence": 1.0},
    )
    monkeypatch.setattr(
        provider,
        "execute",
        lambda **kwargs: {"content": "ok", "result": "ok"},
    )

    result = provider.prompt("hello")
    assert result["result"]["content"] == "ok"
    assert provider._usage["total_tokens"] == 0
    assert provider._memory["history"][0]["instruction"] == "hello"


def test_prompt_plans_then_executes(monkeypatch):
    provider = OpenAIProvider()
    calls: list[str] = []

    def fake_run(payload):
        calls.append(payload["type"])
        if payload["type"] == "planner":
            return {"intent": "chat", "format": "text", "confidence": 0.95}
        return {"content": "4", "result": "4"}

    monkeypatch.setattr(provider, "_run_llm_provider_impl", fake_run)
    result = provider.prompt("1+1")

    assert calls == ["planner", "chat"]
    assert result["result"]["content"] == "4"
    assert result["steps"][0]["intent"] == "chat"


def test_prompt_skips_planner_when_intent_is_set(monkeypatch):
    provider = OpenAIProvider()
    calls: list[str] = []

    def fake_run(payload):
        calls.append(payload["type"])
        return {"content": "2", "result": "2"}

    monkeypatch.setattr(provider, "_run_llm_provider_impl", fake_run)
    result = provider.prompt("1+1", intent="chat")

    assert calls == ["chat"]
    assert result["steps"][0]["format"] == "text"


def test_prompt_rejects_an_unknown_intent():
    provider = OpenAIProvider()
    with pytest.raises(ValueError, match="Unknown intent"):
        provider.prompt("1+1", intent="conversation")


def test_anthropic_complete_chat_reads_text_blocks(monkeypatch):
    provider = AnthropicProvider()
    monkeypatch.setattr(provider, "_api_key", lambda: "test-key")
    monkeypatch.setattr(
        provider, "get_models", lambda **kwargs: [{"id": "claude-sonnet-4-5"}]
    )
    provider._models_cache = [{"id": "claude-sonnet-4-5"}]

    def fake_request(url, **kwargs):
        assert url.endswith("/messages")
        assert kwargs["payload"]["model"] == "claude-sonnet-4-5"
        return {
            "content": [{"type": "text", "text": json.dumps({"intent": "chat"})}],
            "usage": {"input_tokens": 3, "output_tokens": 2},
        }

    monkeypatch.setattr(
        "aiproviders.providers.anthropic.request_json",
        fake_request,
    )
    content, usage = provider._complete_chat(
        [{"role": "system", "content": "plan"}, {"role": "user", "content": "hi"}],
        json_schema={"type": "object"},
    )
    assert json.loads(content)["intent"] == "chat"
    assert usage["total_tokens"] == 5


def test_google_complete_chat_reads_candidates(monkeypatch):
    provider = GoogleProvider()
    monkeypatch.setattr(provider, "_api_key", lambda: "test-key")
    provider._models_cache = [{"id": "gemini-3.1-flash-lite"}]

    def fake_request(url, **kwargs):
        assert "gemini-3.1-flash-lite:generateContent" in url
        schema = kwargs["payload"]["generationConfig"]["responseSchema"]
        assert "additionalProperties" not in schema
        return {
            "candidates": [
                {"content": {"parts": [{"text": json.dumps({"format": "json"})}]}}
            ],
            "usageMetadata": {
                "promptTokenCount": 4,
                "candidatesTokenCount": 1,
                "totalTokenCount": 5,
            },
        }

    monkeypatch.setattr("aiproviders.providers.google.request_json", fake_request)
    content, usage = provider._complete_chat(
        [{"role": "user", "content": "hi"}],
        json_schema={"type": "object", "additionalProperties": False},
    )
    assert json.loads(content)["format"] == "json"
    assert usage["total_tokens"] == 5
