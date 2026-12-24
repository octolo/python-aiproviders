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


def test_first_does_not_retry_or_mask_a_programming_error(monkeypatch):
    openai = OpenAIProvider()
    scaleway = ScalewayProvider()
    calls: list[str] = []

    def openai_run(payload):
        calls.append("openai")
        raise ValueError("Unknown intent: broken")

    def scaleway_run(payload):
        calls.append("scaleway")
        return {"content": "should not run", "result": "should not run"}

    monkeypatch.setattr(openai, "run_llm_provider", openai_run)
    monkeypatch.setattr(scaleway, "run_llm_provider", scaleway_run)
    monkeypatch.setattr(
        "aiproviders.fallback.get_providers",
        lambda **kwargs: [openai, scaleway],
    )

    with pytest.raises(ValueError, match="Unknown intent"):
        prompt("extract facts", first=True)

    assert calls == ["openai"]


def test_first_retries_only_recoverable_provider_errors(monkeypatch):
    openai = OpenAIProvider()
    scaleway = ScalewayProvider()
    calls: list[str] = []

    def openai_run(payload):
        calls.append("openai")
        raise TimeoutError("provider timed out")

    def scaleway_run(payload):
        calls.append("scaleway")
        if payload["type"] == "planner":
            return {"intent": "chat", "format": "text", "confidence": 1.0}
        return {"content": "ok", "result": "ok"}

    monkeypatch.setattr(openai, "run_llm_provider", openai_run)
    monkeypatch.setattr(scaleway, "run_llm_provider", scaleway_run)
    monkeypatch.setattr(
        "aiproviders.fallback.get_providers",
        lambda **kwargs: [openai, scaleway],
    )

    results = prompt("Dis bonjour", first=True)
    assert calls[0] == "openai"
    assert "scaleway" in calls
    assert results[0]["result"]["result"]["content"] == "ok"


def test_first_honors_an_explicit_provider_allowlist(monkeypatch):
    openai = OpenAIProvider()
    scaleway = ScalewayProvider()
    calls: list[str] = []

    def openai_run(payload):
        calls.append("openai")
        raise NoTokenError("openai: Missing API_KEY")

    def scaleway_run(payload):
        calls.append("scaleway")
        if payload["type"] == "planner":
            return {"intent": "chat", "format": "text", "confidence": 1.0}
        return {"content": "ok", "result": "ok"}

    monkeypatch.setattr(openai, "run_llm_provider", openai_run)
    monkeypatch.setattr(scaleway, "run_llm_provider", scaleway_run)
    monkeypatch.setattr(
        "aiproviders.fallback.get_providers",
        lambda **kwargs: [openai, scaleway],
    )

    results = prompt(
        "Dis bonjour",
        first=True,
        allowed_providers=["scaleway"],
    )
    assert calls == ["scaleway", "scaleway"]
    assert "openai" not in calls
    assert results[0]["name"] == "scaleway"


def test_allowlist_does_not_widen_when_the_allowed_provider_fails(monkeypatch):
    openai = OpenAIProvider()
    scaleway = ScalewayProvider()
    calls: list[str] = []

    def openai_run(payload):
        calls.append("openai")
        return {"content": "nope", "result": "nope"}

    def scaleway_run(payload):
        calls.append("scaleway")
        raise NoTokenError("scaleway: Missing API_KEY")

    monkeypatch.setattr(openai, "run_llm_provider", openai_run)
    monkeypatch.setattr(scaleway, "run_llm_provider", scaleway_run)
    monkeypatch.setattr(
        "aiproviders.fallback.get_providers",
        lambda **kwargs: [openai, scaleway],
    )

    results = prompt(
        "Dis bonjour",
        first=True,
        allowed_providers=["scaleway"],
    )
    assert calls == ["scaleway"]
    assert "openai" not in calls
    assert results[0]["error"]


def test_allowlist_intersects_execution_and_environment(monkeypatch):
    openai = OpenAIProvider()
    scaleway = ScalewayProvider()
    calls: list[str] = []

    def openai_run(payload):
        calls.append("openai")
        raise NoTokenError("openai: Missing API_KEY")

    def scaleway_run(payload):
        calls.append("scaleway")
        if payload["type"] == "planner":
            return {"intent": "chat", "format": "text", "confidence": 1.0}
        return {"content": "ok", "result": "ok"}

    monkeypatch.setattr(openai, "run_llm_provider", openai_run)
    monkeypatch.setattr(scaleway, "run_llm_provider", scaleway_run)
    monkeypatch.setattr(
        "aiproviders.fallback.get_providers",
        lambda **kwargs: [openai, scaleway],
    )
    monkeypatch.setenv("AIPROVIDERS_ALLOWED_PROVIDERS", "openai,scaleway")

    results = prompt(
        "Dis bonjour",
        first=True,
        allowed_providers=["scaleway", "llama"],
    )
    assert "openai" not in calls
    assert calls[0] == "scaleway"
    assert results[0]["name"] == "scaleway"


def test_first_retries_the_next_config_slot(monkeypatch):
    openai = OpenAIProvider()
    if not hasattr(openai, "get_config_indexes"):
        pytest.skip("ProviderKit config indexes are unavailable")
    calls: list[tuple[str, int]] = []

    def openai_run(payload):
        calls.append((payload["type"], openai.config_index))
        if openai.config_index == 1:
            raise NoTokenError("openai: insufficient_quota")
        if payload["type"] == "planner":
            return {"intent": "extract", "format": "json", "confidence": 1.0}
        return {"content": "ok", "result": {"entities": []}}

    monkeypatch.setattr(openai, "run_llm_provider", openai_run)
    monkeypatch.setattr(openai, "is_config_ready", lambda config=None: True)
    monkeypatch.setattr(openai, "are_packages_installed", lambda: True)
    monkeypatch.setattr(
        "aiproviders.fallback.get_providers",
        lambda **kwargs: [openai],
    )
    monkeypatch.setenv("OPENAI_API_KEY", "key-1")
    monkeypatch.setenv("OPENAI_API_KEY_2", "key-2")

    results = prompt("extract facts", first=True)

    assert openai.get_config_indexes() == [1, 2]
    assert calls[0] == ("planner", 1)
    assert ("planner", 2) in calls
    assert results[0]["name"] == "openai"
    assert "error" not in results[0]


def test_empty_allowlist_intersection_does_not_call_any_provider(monkeypatch):
    openai = OpenAIProvider()
    scaleway = ScalewayProvider()
    calls: list[str] = []

    monkeypatch.setattr(
        openai, "run_llm_provider", lambda payload: calls.append("openai")
    )
    monkeypatch.setattr(
        scaleway, "run_llm_provider", lambda payload: calls.append("scaleway")
    )
    monkeypatch.setattr(
        "aiproviders.fallback.get_providers",
        lambda **kwargs: [openai, scaleway],
    )
    monkeypatch.setenv("AIPROVIDERS_ALLOWED_PROVIDERS", "openai")

    with pytest.raises(NoTokenError, match="allow"):
        prompt("Dis bonjour", first=True, allowed_providers=["scaleway"])
    assert calls == []
