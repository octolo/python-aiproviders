import threading

import pytest
from aiproviders.agent import Agent
from aiproviders.contracts import RunRequest
from aiproviders.exceptions import BudgetExceededError, UnsupportedCapabilityError
from aiproviders.providers.openai import OpenAIProvider
from aiproviders.routing import Route, Router, RoutingPolicy


def _named(provider: OpenAIProvider, name: str) -> OpenAIProvider:
    provider.name = name
    return provider


def test_prompt_facade_still_plans_then_executes(monkeypatch):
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
    assert result["memory"]["history"][0]["intent"] == "chat"
    assert [item["intent"] for item in result["traces"]] == ["planner", "chat"]


def test_second_step_receives_previous_result_and_state(monkeypatch):
    provider = OpenAIProvider()
    seen: list[dict] = []

    def fake_execute(**kwargs):
        seen.append(kwargs.get("context") or {})
        if len(seen) == 1:
            return {
                "result": "first",
                "next": "continue",
                "state": {"cursor": 1},
            }
        return {"result": "second"}

    monkeypatch.setattr(
        provider,
        "plan",
        lambda *args, **kwargs: {"intent": "chat", "format": "text", "confidence": 1.0},
    )
    monkeypatch.setattr(provider, "execute", fake_execute)
    result = provider.prompt("start")

    assert result["result"]["result"] == "second"
    assert seen[1]["previous_result"]["result"] == "first"
    assert seen[1]["state"]["cursor"] == 1
    assert result["memory"]["state"]["cursor"] == 1


def test_concurrent_prompt_runs_keep_independent_usage(monkeypatch):
    provider = OpenAIProvider()
    barrier = threading.Barrier(2)

    def fake_run(payload):
        barrier.wait(timeout=2)
        tokens = 3 if payload.get("instruction") == "alpha" else 9
        return {
            "content": payload.get("instruction"),
            "result": payload.get("instruction"),
            "usage": {
                "input_tokens": tokens,
                "output_tokens": 0,
                "total_tokens": tokens,
                "total_cost": None,
            },
        }

    monkeypatch.setattr(provider, "_run_llm_provider_impl", fake_run)
    results: dict[str, dict] = {}
    errors: list[BaseException] = []

    def run(instruction: str) -> None:
        try:
            results[instruction] = provider.prompt(instruction, intent="chat")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    first = threading.Thread(target=run, args=("alpha",))
    second = threading.Thread(target=run, args=("beta",))
    first.start()
    second.start()
    first.join()
    second.join()

    assert errors == []
    assert results["alpha"]["usage"]["total_tokens"] == 3
    assert results["beta"]["usage"]["total_tokens"] == 9


def test_router_sends_each_intent_to_the_configured_provider():
    planner = _named(OpenAIProvider(), "provider-a")
    analyzer = _named(OpenAIProvider(), "provider-b")
    generator = _named(OpenAIProvider(), "provider-c")
    calls: list[tuple[str, str]] = []

    def bind(provider: OpenAIProvider):
        def run(payload):
            calls.append((provider.name, payload["type"]))
            if payload["type"] == "planner":
                intent = "analyze" if payload["instruction"] == "start" else "generate"
                return {"intent": intent, "format": "json", "confidence": 1.0}
            if payload["type"] == "analyze":
                return {"result": "analyzed", "next": "finish"}
            return {"result": "generated"}

        provider._run_llm_provider_impl = run  # type: ignore[method-assign]

    for item in (planner, analyzer, generator):
        bind(item)

    policy = RoutingPolicy(
        allowed_providers={"provider-a", "provider-b", "provider-c"},
        routes={
            "planner": Route(provider="provider-a", tier="light"),
            "analyze": Route(
                provider="provider-b", requires=frozenset({"structured_json"})
            ),
            "generate": Route(provider="provider-c", tier="balanced"),
        },
    )
    result = Agent(
        planner,
        router=Router([planner, analyzer, generator], policy),
        policy=policy,
    ).run(RunRequest(instruction="start"))

    assert calls == [
        ("provider-a", "planner"),
        ("provider-b", "analyze"),
        ("provider-a", "planner"),
        ("provider-c", "generate"),
    ]
    assert result.result["result"] == "generated"
    assert [item["provider"] for item in result.traces] == [
        "provider-a",
        "provider-b",
        "provider-a",
        "provider-c",
    ]


def test_router_never_calls_a_provider_outside_the_allowlist():
    allowed = _named(OpenAIProvider(), "allowed")
    blocked = _named(OpenAIProvider(), "blocked")
    calls: list[str] = []

    def allowed_run(payload):
        calls.append("allowed")
        if payload["type"] == "planner":
            return {"intent": "chat", "format": "text", "confidence": 1.0}
        return {"content": "ok", "result": "ok"}

    def blocked_run(payload):
        calls.append("blocked")
        raise AssertionError("blocked provider must not be called")

    allowed._run_llm_provider_impl = allowed_run  # type: ignore[method-assign]
    blocked._run_llm_provider_impl = blocked_run  # type: ignore[method-assign]
    policy = RoutingPolicy(allowed_providers={"allowed"})
    result = Agent(
        allowed,
        router=Router([blocked, allowed], policy),
        policy=policy,
    ).run(RunRequest(instruction="hello"))

    assert calls == ["allowed", "allowed"]
    assert result.result["content"] == "ok"


def test_router_rejects_a_missing_capability():
    provider = _named(OpenAIProvider(), "plain")
    provider.capabilities = lambda: frozenset({"chat"})  # type: ignore[method-assign]
    policy = RoutingPolicy(
        routes={"planner": Route(requires=frozenset({"structured_json"}))}
    )
    with pytest.raises(UnsupportedCapabilityError):
        Agent(provider, router=Router([provider], policy), policy=policy).run(
            RunRequest(instruction="hello")
        )


def test_token_budget_stops_the_next_call(monkeypatch):
    provider = OpenAIProvider()

    def fake_run(payload):
        return {
            "content": "ok",
            "result": "ok",
            "next": "again",
            "usage": {
                "input_tokens": 8,
                "output_tokens": 0,
                "total_tokens": 8,
                "total_cost": 0.0,
            },
        }

    monkeypatch.setattr(provider, "_run_llm_provider_impl", fake_run)
    with pytest.raises(BudgetExceededError, match="Token budget"):
        provider.prompt("hello", intent="chat", budget={"max_tokens": 8})


def test_unknown_cost_blocks_a_strict_monetary_budget(monkeypatch):
    provider = OpenAIProvider()

    def fake_run(payload):
        return {
            "content": "ok",
            "result": "ok",
            "next": "again",
            "usage": {
                "input_tokens": 1,
                "output_tokens": 1,
                "total_tokens": 2,
                "total_cost": None,
            },
        }

    monkeypatch.setattr(provider, "_run_llm_provider_impl", fake_run)
    with pytest.raises(BudgetExceededError, match="unknown"):
        provider.prompt("hello", intent="chat", budget={"max_cost": 1.0})


def test_registered_tool_runs_and_disallowed_tool_is_rejected():
    provider = OpenAIProvider()
    provider.register_tool("lookup", lambda instruction: {"result": instruction})
    result = provider.prompt("find ada", intent="lookup")
    assert result["result"]["result"] == "find ada"
    assert result["traces"][0]["type"] == "tool"

    policy = RoutingPolicy(allowed_tools={"other"})
    with pytest.raises(ValueError, match="Tool not allowed"):
        Agent(provider, policy=policy).run(
            RunRequest(instruction="find ada", intent="lookup"),
            forced_intent="lookup",
        )
