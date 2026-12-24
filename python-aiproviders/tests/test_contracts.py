from aiproviders.contracts import (
    ExecutionContext,
    LLMRequest,
    LLMResponse,
    RunRequest,
    RunResult,
)
from aiproviders.providers.openai import OpenAIProvider
from aiproviders.transport import ChatTransport


class FakeAdapter:
    def __init__(self) -> None:
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        return LLMResponse(
            content='{"result": "ok"}',
            provider="fake",
            model=request.model,
            usage={
                "input_tokens": 2,
                "output_tokens": 1,
                "total_tokens": 3,
                "total_cost": None,
            },
            finish_reason="stop",
        )


def test_transport_contract_uses_the_explicit_model():
    adapter = FakeAdapter()
    request = LLMRequest(
        model="contract-model",
        messages=[{"role": "user", "content": "hello"}],
        schema={"type": "object"},
        schema_name="ContractResponse",
    )

    response = adapter.complete(request)

    assert adapter.requests == [request]
    assert response.model == "contract-model"
    assert response.provider == "fake"
    assert response.usage["total_cost"] is None
    assert response.finish_reason == "stop"


def test_chat_transport_normalizes_a_provider_completion(monkeypatch):
    provider = OpenAIProvider()
    seen: dict[str, object] = {}

    def fake_complete(messages, **kwargs):
        seen["model"] = kwargs.get("model")
        seen["schema"] = kwargs.get("json_schema")
        seen["messages"] = messages
        return '{"result": "ok"}', {
            "input_tokens": 1,
            "output_tokens": 1,
            "total_tokens": 2,
            "total_cost": None,
        }

    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    transport = ChatTransport(provider)
    response = transport.complete(
        LLMRequest(
            model="gpt-4.1-mini",
            messages=[{"role": "user", "content": "hi"}],
            schema={"type": "object", "properties": {"result": {"type": "string"}}},
        )
    )

    assert seen["model"] == "gpt-4.1-mini"
    assert seen["schema"]["type"] == "object"
    assert response.provider == "openai"
    assert response.model == "gpt-4.1-mini"
    assert response.content == '{"result": "ok"}'
    assert response.usage["total_tokens"] == 2


def test_execution_context_keeps_usage_and_unknown_cost():
    context = ExecutionContext(
        run_id="run-1",
        request=RunRequest(instruction="hello", request_id="req-1"),
    )
    context.record_usage(
        {
            "input_tokens": 3,
            "output_tokens": 2,
            "total_tokens": 5,
            "total_cost": None,
        },
        intent="planner",
    )
    usage = context.aggregated_usage()
    assert usage["total_tokens"] == 5
    assert usage["total_cost"] is None
    assert usage["steps"][0]["intent"] == "planner"


def test_run_result_keeps_the_historical_prompt_shape():
    result = RunResult(
        result={"content": "ok"},
        state={"step": 1},
        traces=[{"intent": "chat"}],
        usage={"total_tokens": 4, "total_cost": None},
        steps=[{"step": 1, "intent": "chat"}],
        status="completed",
        cost=None,
    )
    payload = result.as_prompt_payload()
    assert payload["result"]["content"] == "ok"
    assert payload["memory"]["state"]["step"] == 1
    assert payload["usage"]["total_cost"] is None
    assert payload["steps"][0]["intent"] == "chat"
