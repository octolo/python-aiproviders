from aiproviders.contracts import LLMRequest
from aiproviders.providers.openai import OpenAIProvider
from aiproviders.transport import ChatTransport


def test_complete_passes_the_request_model(monkeypatch):
    provider = OpenAIProvider()
    seen: dict[str, object] = {}

    def fake_complete(messages, **kwargs):
        seen["model"] = kwargs.get("model")
        seen["max_output_tokens"] = kwargs.get("max_output_tokens")
        return "ok", {"total_tokens": 1, "total_cost": None}

    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    response = provider.complete(
        LLMRequest(
            model="explicit-model",
            messages=[{"role": "user", "content": "hi"}],
            max_output_tokens=32,
        )
    )

    assert seen["model"] == "explicit-model"
    assert seen["max_output_tokens"] == 32
    assert response.model == "explicit-model"
    assert response.provider == "openai"
    assert response.content == "ok"


def test_openai_compat_uses_the_explicit_model(monkeypatch):
    provider = OpenAIProvider()
    captured: dict[str, object] = {}

    class FakeCompletions:
        def create(self, **kwargs):
            captured.update(kwargs)

            class Message:
                content = "hello"

            class Choice:
                message = Message()

            class Usage:
                prompt_tokens = 1
                completion_tokens = 1
                total_tokens = 2

            class Response:
                choices = [Choice()]
                usage = Usage()

            return Response()

    class FakeClient:
        chat = type("Chat", (), {"completions": FakeCompletions()})()

    monkeypatch.setattr(type(provider), "client", property(lambda self: FakeClient()))
    content, usage = provider._complete_chat(
        [{"role": "user", "content": "hi"}],
        model="gpt-explicit",
        max_output_tokens=16,
    )

    assert content == "hello"
    assert captured["model"] == "gpt-explicit"
    assert captured["max_tokens"] == 16
    assert usage["total_tokens"] == 2


def test_chat_completion_forwards_the_active_model(monkeypatch):
    provider = OpenAIProvider()
    seen: dict[str, object] = {}

    def fake_complete(messages, **kwargs):
        seen["model"] = kwargs.get("model")
        return '{"result": "ok"}', None

    monkeypatch.setattr(
        provider,
        "get_models",
        lambda **kwargs: [{"id": "gpt-4.1"}, {"id": "gpt-4.1-mini"}],
    )
    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    provider.run_llm_provider(
        {"type": "chat", "instruction": "hi", "output_type": "json", "tier": "light"}
    )

    assert seen["model"] == "gpt-4.1-mini"
    assert getattr(provider, "_active_tier", None) is None


def test_transport_uses_provider_complete(monkeypatch):
    provider = OpenAIProvider()

    def fake_complete(request):
        from aiproviders.contracts import LLMResponse

        return LLMResponse(
            content="from-complete",
            provider="openai",
            model=request.model,
            usage={"total_tokens": 3},
        )

    monkeypatch.setattr(provider, "complete", fake_complete)
    response = ChatTransport(provider).complete(
        LLMRequest(model="m1", messages=[{"role": "user", "content": "hi"}])
    )
    assert response.content == "from-complete"
    assert response.model == "m1"
