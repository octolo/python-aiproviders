import pytest
from aiproviders.agent import Agent
from aiproviders.contracts import RunRequest
from aiproviders.exceptions import NoTokenError
from aiproviders.helpers import prompt
from aiproviders.providers.openai import OpenAIProvider
from aiproviders.providers.scaleway import ScalewayProvider


def _ready(provider, name: str, calls: list[str]):
    provider.name = name

    def run(payload):
        calls.append(name)
        if payload["type"] == "planner":
            return {"intent": "chat", "format": "text", "confidence": 1.0}
        return {"content": f"{name}-ok", "result": f"{name}-ok"}

    provider.run_llm_provider = run
    provider.is_config_ready = lambda: True
    provider.are_packages_installed = lambda: True
    return provider


def test_compare_mode_honors_allowlist(monkeypatch):
    calls: list[str] = []
    openai = _ready(OpenAIProvider(), "openai", calls)
    scaleway = _ready(ScalewayProvider(), "scaleway", calls)
    monkeypatch.setattr(
        "aiproviders.fallback.get_providers",
        lambda **kwargs: [openai, scaleway],
    )

    results = prompt("Dis bonjour", first=False, allowed_providers=["scaleway"])

    assert calls == ["scaleway", "scaleway"]
    assert [item["name"] for item in results] == ["scaleway"]
    assert "openai" not in calls


def test_empty_env_allowlist_calls_nobody(monkeypatch):
    calls: list[str] = []
    openai = _ready(OpenAIProvider(), "openai", calls)
    monkeypatch.setattr(
        "aiproviders.fallback.get_providers",
        lambda **kwargs: [openai],
    )
    monkeypatch.setenv("AIPROVIDERS_ALLOWED_PROVIDERS", "")

    with pytest.raises(NoTokenError, match="allow"):
        prompt("Dis bonjour", first=False)
    assert calls == []


def test_compare_mode_empty_allowlist_calls_nobody(monkeypatch):
    calls: list[str] = []
    openai = _ready(OpenAIProvider(), "openai", calls)
    monkeypatch.setattr(
        "aiproviders.fallback.get_providers",
        lambda **kwargs: [openai],
    )

    with pytest.raises(NoTokenError, match="allow"):
        prompt("Dis bonjour", first=False, allowed_providers=[])
    assert calls == []


def test_direct_agent_run_honors_request_intent_without_planner(monkeypatch):
    provider = OpenAIProvider()
    seen: list[str] = []

    def fake_run(payload):
        seen.append(payload["type"])
        return {"content": "ok", "result": "ok"}

    monkeypatch.setattr(provider, "_run_llm_provider_impl", fake_run)
    result = Agent(provider).run(
        RunRequest(
            instruction="summarize this",
            intent="summarize",
            output_type="text",
        )
    )

    assert seen == ["summarize"]
    assert result.result["content"] == "ok"


def test_direct_agent_run_rejects_conflicting_forced_intent(monkeypatch):
    provider = OpenAIProvider()
    monkeypatch.setattr(
        provider,
        "_run_llm_provider_impl",
        lambda payload: {"content": "ok", "result": "ok"},
    )
    with pytest.raises(ValueError, match="Conflicting intent"):
        Agent(provider).run(
            RunRequest(instruction="hello", intent="summarize"),
            forced_intent="chat",
        )


def test_direct_agent_run_uses_messages_when_conversation_is_absent(monkeypatch):
    provider = OpenAIProvider()
    seen: dict[str, object] = {}

    def fake_execute(**kwargs):
        seen["conversation"] = kwargs.get("conversation")
        return {"content": "ok", "result": "ok"}

    monkeypatch.setattr(
        provider,
        "execute",
        fake_execute,
    )
    Agent(provider).run(
        RunRequest(
            instruction="continue",
            intent="chat",
            output_type="text",
            messages=[{"role": "user", "content": "hello"}],
        )
    )
    assert seen["conversation"] == [{"role": "user", "content": "hello"}]
