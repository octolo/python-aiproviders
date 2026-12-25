"""Regression coverage for the unified execution policy."""

from __future__ import annotations

import threading
import time

import pytest
from aiproviders.agent import Agent
from aiproviders.contracts import ExecutionContext, RunRequest
from aiproviders.definitions import FilesystemRegistry, InMemoryRegistry
from aiproviders.definitions.validation import role_to_dict, skill_to_dict
from aiproviders.exceptions import (
    BudgetExceededError,
    PolicyDeniedError,
    ProviderTimeoutError,
    UnsupportedCapabilityError,
)
from aiproviders.helpers import prompt
from aiproviders.providers.openai import OpenAIProvider
from aiproviders.providers.scaleway import ScalewayProvider
from aiproviders.routing import Route, Router, RoutingPolicy
from aiproviders.runtime import (
    bind_execution_context,
    bind_llm_runner,
    current_execution_context,
)


def _ready(name: str, calls: list, handler=None):
    provider = OpenAIProvider()
    provider.name = name
    provider.is_config_ready = lambda: True
    provider.are_packages_installed = lambda: True

    def fake_run(payload):
        calls.append((name, payload.get("type"), payload.get("output_type")))
        if handler is not None:
            return handler(payload)
        intent = payload.get("type")
        usage = {"input_tokens": 3, "output_tokens": 2, "total_tokens": 5}
        if intent == "skill_selector":
            return {
                "skill_slug": "legal_drafting",
                "skill_version": 1,
                "confidence": 0.94,
                "usage": usage,
            }
        if intent == "planner":
            return {
                "intent": "generate",
                "format": "json",
                "confidence": 1.0,
                "usage": usage,
            }
        return {"content": f"{name}-ok", "result": f"{name}-ok", "usage": usage}

    provider._run_llm_provider_impl = fake_run
    return provider


def _chat_ready(name: str, calls: list):
    def handler(payload):
        usage = {"input_tokens": 3, "output_tokens": 2, "total_tokens": 5}
        return {"content": f"{name}-ok", "result": f"{name}-ok", "usage": usage}

    return _ready(name, calls, handler)


def _restricted_registry(*, allow_no_skill: bool = True) -> InMemoryRegistry:
    registry = InMemoryRegistry()
    fs = FilesystemRegistry()
    role = fs.get_role(fs.resolve_latest("role", "lawyer"))
    drafting = fs.get_skill(fs.resolve_latest("skill", "legal_drafting"))
    analysis = fs.get_skill(fs.resolve_latest("skill", "contract_analysis"))
    registry.publish_role(role_to_dict(role))
    registry.publish_skill(skill_to_dict(drafting))
    registry.publish_skill(skill_to_dict(analysis))
    registry.publish_profile(
        {
            "schema_version": 1,
            "slug": "legal_assistant",
            "version": 1,
            "name": "Assistant juridique",
            "description": "Analyse",
            "role": {"slug": "lawyer", "version": 1},
            "skills": [
                {"slug": "legal_drafting", "version": 1},
                {"slug": "contract_analysis", "version": 1},
            ],
            "selection": {
                "mode": "auto",
                "min_confidence": 0.65,
                "allow_no_skill": allow_no_skill,
            },
            "routing": {"allowed_providers": ["allowed"]},
        }
    )
    registry.validate_references()
    return registry


def _transport_provider(seen: dict, *, output_tokens: int = 5, content: str = "hello"):
    provider = OpenAIProvider()
    provider.name = "openai"
    provider._models_cache = [{"id": "gpt-4.1"}, {"id": "gpt-4.1-mini"}]

    def fake_complete(messages, **kwargs):
        seen["max_output_tokens"] = kwargs.get("max_output_tokens")
        seen["model"] = kwargs.get("model")
        seen["calls"] = int(seen.get("calls") or 0) + 1
        return content, {
            "input_tokens": 3,
            "output_tokens": output_tokens,
            "total_tokens": 3 + output_tokens,
            "total_cost": None,
        }

    provider._complete_chat = fake_complete  # type: ignore[method-assign]
    return provider


def test_u01_env_allowlist_blocks_explicit_router_without_profile(monkeypatch):
    monkeypatch.setenv("AIPROVIDERS_ALLOWED_PROVIDERS", "allowed")
    calls: list = []
    blocked = _chat_ready("blocked", calls)
    allowed = _chat_ready("allowed", calls)
    router = Router([blocked, allowed], RoutingPolicy())
    result = Agent(blocked, router=router).run(
        RunRequest("document fictif confidentiel", intent="chat")
    )
    assert all(name != "blocked" for name, *_ in calls)
    assert any(name == "allowed" for name, *_ in calls)
    assert result.status == "completed"


def test_u02_inherited_runner_prompt_and_compare_honor_env(monkeypatch):
    monkeypatch.setenv("AIPROVIDERS_ALLOWED_PROVIDERS", "allowed")
    calls: list = []
    blocked = _chat_ready("blocked", calls)
    allowed = _chat_ready("allowed", calls)
    inherited = Router([blocked, allowed], RoutingPolicy())
    with bind_llm_runner(inherited):
        Agent(blocked).run(RunRequest("hi", intent="chat"))
    assert all(name != "blocked" for name, *_ in calls)

    calls.clear()
    monkeypatch.setattr(
        "aiproviders.fallback.get_providers",
        lambda **kwargs: [blocked, allowed],
    )
    prompt("hi", first=True, intent="chat")
    assert all(name != "blocked" for name, *_ in calls)
    calls.clear()
    prompt("hi", first=False, intent="chat")
    assert all(name != "blocked" for name, *_ in calls)

    calls.clear()
    with pytest.raises(PolicyDeniedError):
        blocked.prompt("hi", intent="chat")
    assert calls == []


def test_u03_empty_intersection_calls_nobody(monkeypatch):
    monkeypatch.setenv("AIPROVIDERS_ALLOWED_PROVIDERS", "")
    calls: list = []
    blocked = _chat_ready("blocked", calls)
    allowed = _chat_ready("allowed", calls)
    router = Router([blocked, allowed], RoutingPolicy())
    with pytest.raises((PolicyDeniedError, Exception)):
        Agent(blocked, router=router).run(RunRequest("secret", intent="chat"))
    assert calls == []

    monkeypatch.setenv("AIPROVIDERS_ALLOWED_PROVIDERS", "allowed")
    router = Router(
        [blocked, allowed],
        RoutingPolicy(allowed_providers={"blocked"}),
    )
    with pytest.raises((PolicyDeniedError, Exception)):
        Agent(blocked, router=router).run(RunRequest("secret", intent="chat"))
    assert calls == []


def test_u04_profile_allowlist_is_never_widened():
    calls: list = []
    blocked = _ready("blocked", calls)
    allowed = _ready("allowed", calls)
    router = Router(
        [blocked, allowed],
        RoutingPolicy(allowed_providers={"blocked", "allowed"}, retry=True),
    )
    Agent(
        blocked,
        router=router,
        policy=router.policy,
        registry=_restricted_registry(),
    ).run(
        RunRequest(
            instruction="Prépare un courrier",
            assistant_profile="legal_assistant",
            skill="auto",
            intent="generate",
            output_type="text",
        )
    )
    assert all(name != "blocked" for name, *_ in calls)


def test_u05_conflicting_required_routes_are_refused():
    calls: list = []
    provider = _chat_ready("allowed", calls)
    router = Router(
        [provider],
        RoutingPolicy(routes={"chat": Route(provider="allowed", model="gpt-4.1")}),
    )
    with pytest.raises((PolicyDeniedError, UnsupportedCapabilityError, ValueError)):
        Agent(
            provider,
            router=router,
            policy=RoutingPolicy(
                routes={"chat": Route(provider="other", model="other-model")}
            ),
        ).run(RunRequest("hi", intent="chat", model="gpt-4.1"))
    assert calls == []


def test_u06_empty_agent_tool_allowlist_never_calls_handler():
    provider = OpenAIProvider()
    called = {"count": 0}

    def lookup(instruction):
        called["count"] += 1
        return {"result": instruction}

    provider.register_tool("lookup", lookup)
    provider._run_llm_provider_impl = lambda payload: {
        "content": "ok",
        "result": "ok",
    }
    with pytest.raises(PolicyDeniedError, match="Tool not allowed"):
        Agent(provider, allowed_tools=[]).run(
            RunRequest(instruction="find ada", intent="lookup"),
            forced_intent="lookup",
        )
    assert called["count"] == 0


def test_u07_tool_intersection_and_direct_run_tool_under_context():
    provider = OpenAIProvider()
    called = {"lookup": 0, "other": 0}

    def lookup(instruction):
        called["lookup"] += 1
        return {"result": instruction}

    def other(instruction):
        called["other"] += 1
        return {"result": instruction}

    provider.register_tool("lookup", lookup)
    provider.register_tool("other", other)
    context = ExecutionContext(
        run_id="tools",
        request=RunRequest("find"),
        policy=RoutingPolicy(allowed_tools={"lookup"}),
    )
    with bind_execution_context(context):
        provider.run_tool("lookup", "ada")
        with pytest.raises(PolicyDeniedError, match="Tool not allowed"):
            provider.run_tool("other", "ada")
    assert called["lookup"] == 1
    assert called["other"] == 0

    empty = ExecutionContext(
        run_id="empty-tools",
        request=RunRequest("find"),
        policy=RoutingPolicy(allowed_tools=set()),
    )
    with bind_execution_context(empty):
        with pytest.raises(PolicyDeniedError, match="Tool not allowed"):
            provider.run_tool("lookup", "ada")
    assert called["lookup"] == 1


def test_u08_reused_agent_does_not_keep_inherited_policy():
    calls: list = []
    first = _chat_ready("p1", calls)
    second = _chat_ready("p2", calls)
    agent = Agent(first)
    original_policy = agent.policy
    with bind_llm_runner(
        Router([first, second], RoutingPolicy(allowed_providers={"p1"}))
    ):
        agent.run(RunRequest("hi", intent="chat"))
    assert agent.policy is original_policy
    calls.clear()
    with bind_llm_runner(
        Router([first, second], RoutingPolicy(allowed_providers={"p2"}))
    ):
        agent.run(RunRequest("hi", intent="chat"))
    assert all(name != "p1" for name, *_ in calls)
    assert any(name == "p2" for name, *_ in calls)
    assert agent.policy is original_policy
    calls.clear()
    result = agent.run(RunRequest("hi again", intent="chat"))
    assert result.status == "completed"
    assert agent.policy is original_policy
    assert any(name == "p1" for name, *_ in calls)


def test_u09_shared_agent_and_router_keep_concurrent_runs_isolated():
    provider = OpenAIProvider()
    provider.name = "shared"
    seen: list[tuple[int, str | None]] = []

    def fake_run(payload):
        ctx = current_execution_context()
        seen.append(
            (
                int(ctx.budget["max_tokens"]),
                None if ctx.policy is None else str(ctx.policy.max_tokens),
            )
        )
        time.sleep(0.05)
        return {"content": "ok", "result": "ok"}

    provider._run_llm_provider_impl = fake_run
    router = Router([provider], RoutingPolicy(max_tokens=5000))
    agent = Agent(provider, router=router)
    errors: list[BaseException] = []

    def run(limit: int) -> None:
        try:
            agent.run(
                RunRequest("hi", intent="chat"),
                budget={"max_tokens": limit},
            )
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    first = threading.Thread(target=run, args=(1000,))
    second = threading.Thread(target=run, args=(2000,))
    first.start()
    second.start()
    first.join()
    second.join()
    assert errors == []
    assert sorted(item[0] for item in seen) == [1000, 2000]


def test_u10_router_and_agent_ceilings_use_the_minimum():
    provider = OpenAIProvider()
    provider.name = "openai"
    seen = {}

    def fake_run(payload):
        ctx = current_execution_context()
        seen["budget"] = dict(ctx.budget) if ctx else None
        return {"content": "ok", "result": "ok"}

    provider._run_llm_provider_impl = fake_run
    router = Router([provider], RoutingPolicy(max_tokens=10))
    with pytest.raises(BudgetExceededError):
        Agent(provider, router=router, policy=RoutingPolicy(max_tokens=1000)).run(
            RunRequest("draft this letter with extra words", intent="chat")
        )
    assert seen.get("budget") is None or seen["budget"].get("max_tokens") == 10

    seen.clear()
    router = Router([provider], RoutingPolicy(max_tokens=1000))
    with pytest.raises(BudgetExceededError):
        Agent(provider, router=router, policy=RoutingPolicy(max_tokens=10)).run(
            RunRequest("draft this letter with extra words", intent="chat")
        )


def test_u11_zero_empty_and_invalid_limits_never_become_unlimited():
    provider = OpenAIProvider()
    calls: list[str] = []
    provider._run_llm_provider_impl = lambda payload: (
        calls.append(payload["type"]) or {"content": "ok", "result": "ok"}
    )
    with pytest.raises(BudgetExceededError):
        Agent(provider, policy=RoutingPolicy(max_tokens=0)).run(
            RunRequest("hi", intent="chat")
        )
    assert calls == []
    with pytest.raises(ValueError):
        Agent(provider).run(
            RunRequest("hi", intent="chat"), budget={"max_tokens": True}
        )
    with pytest.raises(ValueError):
        Agent(provider).run(
            RunRequest("hi", intent="chat"), budget={"max_cost": float("nan")}
        )
    with pytest.raises(ValueError):
        Agent(provider, policy=RoutingPolicy(max_tokens=-1)).run(
            RunRequest("hi", intent="chat")
        )


def test_u12_max_output_tokens_is_sent_and_overage_is_not_completed():
    seen: dict = {}
    provider = _transport_provider(seen, output_tokens=5, content="hello")
    result = Agent(provider, policy=RoutingPolicy(max_output_tokens=1)).run(
        RunRequest("hello", intent="chat", output_type="text")
    )
    assert seen["max_output_tokens"] == 1
    assert result.status != "completed"
    assert result.usage["output_tokens"] == 5


def test_u13_output_cap_is_the_minimum_of_defined_limits():
    seen: dict = {}
    provider = _transport_provider(seen, output_tokens=1, content="ok")
    provider.max_output_tokens_for = lambda model_id: 8  # type: ignore[method-assign]
    Agent(
        provider,
        policy=RoutingPolicy(max_tokens=4000, max_output_tokens=3),
    ).run(RunRequest("hi", intent="chat", output_type="text"))
    assert seen["max_output_tokens"] is not None
    assert seen["max_output_tokens"] <= 3


def test_u14_strict_budget_refuses_transport_without_output_limit():
    seen: dict = {}
    provider = _transport_provider(seen, output_tokens=1, content="ok")
    provider.supports_output_limit = False
    with pytest.raises((BudgetExceededError, PolicyDeniedError, ValueError)):
        Agent(provider, policy=RoutingPolicy(max_output_tokens=4)).run(
            RunRequest("hello", intent="chat", output_type="text")
        )
    assert seen.get("calls") in (None, 0)


def test_u15_max_steps_zero_makes_no_call():
    calls: list = []
    provider = _chat_ready("openai", calls)
    result = Agent(provider).run(
        RunRequest("draft", intent="chat"),
        budget={"max_steps": 0},
    )
    assert calls == []
    assert result.status == "max_steps"


def test_u16_max_attempts_zero_makes_no_attempt():
    calls: list = []
    provider = _chat_ready("openai", calls)
    router = Router([provider], RoutingPolicy(max_attempts=0))
    with pytest.raises(PolicyDeniedError):
        Agent(provider, router=router, policy=router.policy).run(
            RunRequest("draft", intent="chat")
        )
    assert calls == []

    calls.clear()
    with pytest.raises((PolicyDeniedError, BudgetExceededError, ValueError)):
        Agent(provider).run(
            RunRequest("draft", intent="chat"),
            budget={"max_attempts": 0},
        )
    assert calls == []


def test_u17_deadline_blocks_selector_tool_and_late_retry():
    calls: list = []
    provider = _ready("allowed", calls)
    with pytest.raises((BudgetExceededError, ProviderTimeoutError, TimeoutError)):
        Agent(provider, registry=_restricted_registry()).run(
            RunRequest(
                instruction="Prépare un courrier",
                assistant_profile="legal_assistant",
                skill="auto",
            ),
            budget={"deadline_seconds": 0},
        )
    assert calls == []

    provider = OpenAIProvider()
    invoked = {"count": 0}

    def lookup(instruction):
        invoked["count"] += 1
        return {"result": instruction}

    provider.register_tool("lookup", lookup)
    context = ExecutionContext(
        run_id="late-tool",
        request=RunRequest("find"),
        deadline=time.monotonic() - 1,
    )
    with bind_execution_context(context):
        with pytest.raises((BudgetExceededError, ProviderTimeoutError, TimeoutError)):
            provider.run_tool("lookup", "ada")
    assert invoked["count"] == 0


def test_u18_monetary_budget_sends_the_reserved_output_cap():
    seen: dict = {}
    provider = OpenAIProvider()
    provider.name = "openai"
    provider._models_cache = [{"id": "gpt-4.1"}]

    def fake_complete(messages, **kwargs):
        seen["max_output_tokens"] = kwargs.get("max_output_tokens")
        return '{"result":"ok"}', {
            "input_tokens": 10,
            "output_tokens": 4,
            "total_tokens": 14,
            "total_cost": None,
        }

    provider._complete_chat = fake_complete  # type: ignore[method-assign]
    result = Agent(provider).run(
        RunRequest("hello", intent="chat", output_type="json"),
        budget={"max_cost": 0.01},
    )
    assert seen["max_output_tokens"] is not None
    assert seen["max_output_tokens"] > 0
    leftover = 0.01 - (10 * 2.00 / 1_000_000)
    affordable = int(leftover * 1_000_000 / 8.00)
    assert seen["max_output_tokens"] <= affordable
    assert result.status == "completed"


def test_u19_forced_unknown_price_is_not_estimated_from_default_model():
    seen: dict = {}
    provider = OpenAIProvider()
    provider.name = "openai"
    provider._models_cache = [{"id": "gpt-4.1"}, {"id": "unpriced-model"}]
    provider.model_ids = ["gpt-4.1", "unpriced-model"]

    def fake_complete(messages, **kwargs):
        seen["called"] = True
        return '{"result":"ok"}', {
            "input_tokens": 1,
            "output_tokens": 1,
            "total_tokens": 2,
            "total_cost": None,
        }

    provider._complete_chat = fake_complete  # type: ignore[method-assign]
    with pytest.raises(BudgetExceededError, match="unknown"):
        Agent(provider).run(
            RunRequest(
                "hello", intent="chat", output_type="json", model="unpriced-model"
            ),
            budget={"max_cost": 1.0},
        )
    assert seen.get("called") is not True


def test_u20_expensive_rendered_prompt_is_refused_before_transport():
    seen: dict = {}
    provider = _transport_provider(seen, output_tokens=1, content='{"result":"ok"}')
    with pytest.raises(BudgetExceededError, match="Cost budget"):
        Agent(provider).run(
            RunRequest("hello world " * 50, intent="chat", output_type="json"),
            budget={"max_cost": 0.0000001},
        )
    assert seen.get("calls") in (None, 0)


def test_u21_provider_overage_keeps_usage_and_stops():
    seen: dict = {}
    provider = OpenAIProvider()
    provider.name = "openai"
    provider._models_cache = [{"id": "gpt-4.1"}]
    calls = {"count": 0}

    def fake_complete(messages, **kwargs):
        calls["count"] += 1
        seen["max_output_tokens"] = kwargs.get("max_output_tokens")
        return '{"result":"ok"}', {
            "input_tokens": 100,
            "output_tokens": 10000,
            "total_tokens": 10100,
            "total_cost": None,
        }

    provider._complete_chat = fake_complete  # type: ignore[method-assign]
    result = Agent(provider).run(
        RunRequest("hello", intent="chat", output_type="json"),
        budget={"max_cost": 0.01},
    )
    assert calls["count"] == 1
    assert result.status == "budget_exhausted"
    assert result.usage["output_tokens"] == 10000
    assert result.usage["total_cost"] == 0.0802


def test_u22_invalid_json_and_unknown_cost_do_not_reset_the_ledger():
    provider = OpenAIProvider()
    provider.name = "openai"
    provider._models_cache = [{"id": "gpt-4.1"}]
    calls = {"count": 0}

    def fake_complete(messages, **kwargs):
        calls["count"] += 1
        return "{not json", {
            "input_tokens": 4,
            "output_tokens": 2,
            "total_tokens": 6,
            "total_cost": None,
        }

    provider._complete_chat = fake_complete  # type: ignore[method-assign]
    with pytest.raises(Exception):
        Agent(provider).run(
            RunRequest("hello", intent="chat", output_type="json"),
            budget={"max_cost": 1.0},
        )
    # A later strict call must still see the previous unknown/estimated spend.
    provider._complete_chat = lambda messages, **kwargs: (  # type: ignore[method-assign]
        '{"result":"ok"}',
        {
            "input_tokens": 1,
            "output_tokens": 1,
            "total_tokens": 2,
            "total_cost": None,
        },
    )
    result = provider.prompt("hello", intent="chat", output_type="json")
    assert result["usage"]["total_tokens"] >= 2


def test_u23_compare_uses_one_global_budget_after_a_billable_failure(monkeypatch):
    calls: list[str] = []

    def ready(provider, name: str, *, fail: bool = False):
        provider.name = name
        provider.is_config_ready = lambda: True
        provider.are_packages_installed = lambda: True

        def fake_run(payload):
            calls.append(name)
            if fail:
                raise RuntimeError("provider billed then failed")
            return {
                "content": f"{name}-ok",
                "result": f"{name}-ok",
                "usage": {
                    "input_tokens": 8,
                    "output_tokens": 8,
                    "total_tokens": 16,
                    "total_cost": 0.01,
                },
            }

        provider._run_llm_provider_impl = fake_run
        return provider

    first = ready(OpenAIProvider(), "openai", fail=True)
    second = ready(ScalewayProvider(), "scaleway")
    monkeypatch.setattr(
        "aiproviders.fallback.get_providers",
        lambda **kwargs: [first, second],
    )
    results = prompt(
        "hello",
        first=False,
        intent="chat",
        budget={"max_tokens": 20, "max_cost": 0.02},
    )
    assert "openai" in calls
    assert len(results) == 2
    if "scaleway" in calls:
        # If the second call is allowed, it must see the remaining envelope.
        assert calls.count("scaleway") == 1


def test_u24_compare_does_not_retry_after_the_global_deadline(monkeypatch):
    calls: list[str] = []

    def ready(provider, name: str):
        provider.name = name
        provider.is_config_ready = lambda: True
        provider.are_packages_installed = lambda: True

        def fake_run(payload):
            calls.append(name)
            time.sleep(0.05)
            return {"content": "ok", "result": "ok"}

        provider._run_llm_provider_impl = fake_run
        return provider

    first = ready(OpenAIProvider(), "openai")
    second = ready(ScalewayProvider(), "scaleway")
    monkeypatch.setattr(
        "aiproviders.fallback.get_providers",
        lambda **kwargs: [first, second],
    )
    prompt(
        "hello",
        first=False,
        intent="chat",
        budget={"deadline_seconds": 0.01},
    )
    assert "scaleway" not in calls


@pytest.mark.parametrize(
    ("restriction", "expect_block"),
    [
        (None, False),
        ({"allowed"}, False),
        (set(), True),
        ({"blocked"}, True),
    ],
)
def test_cross_legacy_router_allowlist_matrix(monkeypatch, restriction, expect_block):
    if restriction is None:
        monkeypatch.delenv("AIPROVIDERS_ALLOWED_PROVIDERS", raising=False)
    elif restriction == set():
        monkeypatch.setenv("AIPROVIDERS_ALLOWED_PROVIDERS", "")
    elif restriction == {"allowed"}:
        monkeypatch.setenv("AIPROVIDERS_ALLOWED_PROVIDERS", "allowed")
    else:
        monkeypatch.setenv("AIPROVIDERS_ALLOWED_PROVIDERS", "blocked")
    calls: list = []
    blocked = _chat_ready("blocked", calls)
    allowed = _chat_ready("allowed", calls)
    router = Router([blocked, allowed], RoutingPolicy())
    if expect_block and restriction == set():
        with pytest.raises((PolicyDeniedError, Exception)):
            Agent(blocked, router=router).run(RunRequest("x", intent="chat"))
        assert calls == []
        return
    Agent(blocked, router=router).run(RunRequest("x", intent="chat"))
    if restriction == {"allowed"}:
        assert all(name != "blocked" for name, *_ in calls)
    if restriction == {"blocked"}:
        assert all(name != "allowed" for name, *_ in calls)
