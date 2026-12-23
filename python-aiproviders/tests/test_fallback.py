import pytest
from aiproviders.exceptions import NoTokenError, has_usable_llm_response
from aiproviders.helpers import prompt
from aiproviders.providers.openai import OpenAIProvider
from aiproviders.providers.scaleway import ScalewayProvider


def test_missing_api_key_raises_no_token(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    provider = OpenAIProvider()
    with pytest.raises(NoTokenError, match="Missing API_KEY"):
        provider._api_key()


def test_empty_completion_raises_no_token(monkeypatch):
    provider = OpenAIProvider()
    monkeypatch.setattr(provider, "_run_llm_provider_impl", lambda payload: {})
    with pytest.raises(NoTokenError, match="returned no tokens"):
        provider.run_llm_provider({"type": "chat", "instruction": "hi"})


def test_quota_error_is_wrapped_as_no_token(monkeypatch):
    provider = OpenAIProvider()

    def fail(payload):
        raise RuntimeError("HTTP 429 for https://api.openai.com: insufficient_quota")

    monkeypatch.setattr(provider, "_run_llm_provider_impl", fail)
    with pytest.raises(NoTokenError, match="insufficient_quota"):
        provider.run_llm_provider({"type": "chat", "instruction": "hi"})


def test_usable_response_keeps_planner_payload():
    assert has_usable_llm_response(
        {"intent": "extract", "format": "json", "confidence": 0.9}
    )
    assert not has_usable_llm_response({"content": "", "result": "", "format": "json"})


def test_first_retries_the_same_call_on_the_next_provider(monkeypatch):
    openai = OpenAIProvider()
    scaleway = ScalewayProvider()
    calls: list[tuple[str, str]] = []

    def openai_run(payload):
        calls.append(("openai", payload["type"]))
        if payload["type"] == "planner":
            return {"intent": "extract", "format": "json", "confidence": 1.0}
        raise NoTokenError("openai: insufficient_quota")

    def scaleway_run(payload):
        calls.append(("scaleway", payload["type"]))
        return {"content": "ok", "result": {"entities": []}}

    monkeypatch.setattr(openai, "run_llm_provider", openai_run)
    monkeypatch.setattr(scaleway, "run_llm_provider", scaleway_run)
    monkeypatch.setattr(
        "aiproviders.fallback.get_providers",
        lambda **kwargs: [openai, scaleway],
    )

    results = prompt("extract facts", first=True)

    assert calls == [
        ("openai", "planner"),
        ("openai", "extract"),
        ("scaleway", "extract"),
    ]
    assert results[0]["name"] == "scaleway"
    assert results[0]["result"]["result"]["content"] == "ok"
    assert "error" not in results[0]


def test_first_retries_planner_when_the_first_provider_has_no_token(monkeypatch):
    openai = OpenAIProvider()
    scaleway = ScalewayProvider()
    calls: list[tuple[str, str]] = []

    def openai_run(payload):
        calls.append(("openai", payload["type"]))
        raise NoTokenError("openai: Missing API_KEY")

    def scaleway_run(payload):
        calls.append(("scaleway", payload["type"]))
        if payload["type"] == "planner":
            return {"intent": "chat", "format": "text", "confidence": 1.0}
        return {"content": "bonjour", "result": "bonjour"}

    monkeypatch.setattr(openai, "run_llm_provider", openai_run)
    monkeypatch.setattr(scaleway, "run_llm_provider", scaleway_run)
    monkeypatch.setattr(
        "aiproviders.fallback.get_providers",
        lambda **kwargs: [openai, scaleway],
    )

    results = prompt("Dis bonjour", first=True)

    assert calls == [
        ("openai", "planner"),
        ("scaleway", "planner"),
        ("openai", "chat"),
        ("scaleway", "chat"),
    ]
    assert results[0]["result"]["result"]["content"] == "bonjour"
