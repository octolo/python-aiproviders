import pytest
from aiproviders.exceptions import BudgetExceededError, StructuredParseError
from aiproviders.providers.openai import OpenAIProvider


def test_first_call_that_exceeds_token_budget_is_not_completed(monkeypatch):
    provider = OpenAIProvider()

    def fake_run(payload):
        return {
            "content": "ok",
            "result": "ok",
            "usage": {
                "input_tokens": 50,
                "output_tokens": 50,
                "total_tokens": 100,
                "total_cost": 0.1,
            },
        }

    monkeypatch.setattr(provider, "_run_llm_provider_impl", fake_run)
    result = provider.prompt("hello", intent="chat", budget={"max_tokens": 10})
    assert result["status"] == "budget_exhausted"
    assert result["usage"]["total_tokens"] == 100


def test_budget_is_checked_before_the_first_call(monkeypatch):
    provider = OpenAIProvider()
    calls: list[str] = []

    def fake_run(payload):
        calls.append(payload["type"])
        return {"content": "ok", "result": "ok"}

    monkeypatch.setattr(provider, "_run_llm_provider_impl", fake_run)
    with pytest.raises(BudgetExceededError, match="Token budget"):
        provider.prompt("hello world " * 20, intent="chat", budget={"max_tokens": 1})
    assert calls == []


def test_budget_leaves_room_for_output_before_the_call(monkeypatch):
    provider = OpenAIProvider()
    calls: list[str] = []

    def fake_run(payload):
        calls.append(payload["type"])
        return {"content": "ok", "result": "ok"}

    monkeypatch.setattr(provider, "_run_llm_provider_impl", fake_run)
    from aiproviders.summarization import estimate_tokens

    instruction = "hello"
    budget = estimate_tokens(instruction)
    with pytest.raises(BudgetExceededError, match="Token budget"):
        provider.prompt(instruction, intent="chat", budget={"max_tokens": budget})
    assert calls == []


def test_chat_completion_forwards_max_output_tokens(monkeypatch):
    provider = OpenAIProvider()
    provider._models_cache = [{"id": "gpt-4.1"}]
    seen: dict[str, object] = {}

    def fake_complete(messages, **kwargs):
        seen["max_output_tokens"] = kwargs.get("max_output_tokens")
        return '{"result": "ok"}', {
            "input_tokens": 1,
            "output_tokens": 1,
            "total_tokens": 2,
            "total_cost": None,
        }

    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    provider.max_output_tokens_for = lambda model_id: 32  # type: ignore[method-assign]
    provider._chat_completion("chat", instruction="hi", output_type="json")
    assert seen["max_output_tokens"] == 32


def test_invalid_json_still_records_usage(monkeypatch):
    provider = OpenAIProvider()
    provider._models_cache = [{"id": "gpt-4.1"}]

    def fake_complete(messages, **kwargs):
        return "{not json", {
            "input_tokens": 4,
            "output_tokens": 2,
            "total_tokens": 6,
            "total_cost": None,
        }

    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    with pytest.raises(StructuredParseError):
        provider.run_llm_provider(
            {"type": "chat", "instruction": "hi", "output_type": "json"}
        )
    assert provider._usage["total_tokens"] == 6


def test_trace_records_the_model_actually_used(monkeypatch):
    provider = OpenAIProvider()
    provider._models_cache = [{"id": "gpt-4.1"}, {"id": "gpt-4.1-mini"}]

    def fake_complete(messages, **kwargs):
        return '{"result": "ok"}', {
            "input_tokens": 1,
            "output_tokens": 1,
            "total_tokens": 2,
            "total_cost": None,
        }

    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    result = provider.prompt("hello", intent="chat", output_type="json", tier="light")
    llm_traces = [item for item in result["traces"] if item.get("type") == "llm"]
    assert llm_traces
    assert llm_traces[0]["model"]
    assert llm_traces[0]["tier"] == "light"
    assert "total_cost" in llm_traces[0]["usage"]
    assert llm_traces[0]["usage"]["total_cost"] != 0
    assert "duration_ms" in llm_traces[0]
