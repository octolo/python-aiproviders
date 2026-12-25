"""Regression coverage for the stabilization and security plan."""

from __future__ import annotations

import threading
import time

import pytest
from aiproviders.agent import Agent
from aiproviders.contracts import ExecutionContext, RunRequest
from aiproviders.definitions import FilesystemRegistry, InMemoryRegistry
from aiproviders.definitions.exceptions import (
    PolicyResolutionError,
    SkillSelectionError,
)
from aiproviders.definitions.validation import role_to_dict, skill_to_dict
from aiproviders.exceptions import (
    BudgetExceededError,
    NoTokenError,
    PolicyDeniedError,
    ProviderTimeoutError,
    UnsupportedCapabilityError,
    has_usable_llm_response,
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
from aiproviders.skills.selector import SkillSelector
from aiproviders.summarization import estimate_tokens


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


def test_r01_explicit_router_never_calls_blocked_provider_for_selector():
    calls: list = []
    blocked = _ready("blocked", calls)
    allowed = _ready("allowed", calls)
    router = Router(
        [blocked, allowed],
        RoutingPolicy(allowed_providers={"blocked", "allowed"}, retry=True),
    )
    result = Agent(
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
    assert result.status == "completed"
    assert all(name != "blocked" for name, *_ in calls)
    assert ("allowed", "skill_selector", None) in calls or any(
        item[1] == "skill_selector" for item in calls
    )


def test_r02_inherited_runner_uses_effective_profile_policy():
    calls: list = []
    blocked = _ready("blocked", calls)
    allowed = _ready("allowed", calls)
    inherited = Router(
        [blocked, allowed],
        RoutingPolicy(allowed_providers={"blocked", "allowed"}, retry=True),
    )
    with bind_llm_runner(inherited):
        Agent(blocked, registry=_restricted_registry()).run(
            RunRequest(
                instruction="Prépare un courrier",
                assistant_profile="legal_assistant",
                skill="auto",
                intent="generate",
                output_type="text",
            )
        )
    assert all(name != "blocked" for name, *_ in calls)


def test_r04_empty_intersection_calls_nobody():
    calls: list = []
    blocked = _ready("blocked", calls)
    router = Router([blocked], RoutingPolicy(allowed_providers={"blocked"}, retry=True))
    registry = _restricted_registry()
    with pytest.raises((PolicyDeniedError, Exception)):
        Agent(blocked, router=router, policy=router.policy, registry=registry).run(
            RunRequest(
                instruction="Prépare un courrier",
                assistant_profile="legal_assistant",
                skill="auto",
            )
        )
    assert calls == []


def test_r05_direct_provider_outside_policy_sends_nothing():
    calls: list = []
    blocked = _ready("blocked", calls)
    with pytest.raises(PolicyDeniedError):
        Agent(blocked, registry=_restricted_registry()).run(
            RunRequest(
                instruction="Prépare un courrier",
                assistant_profile="legal_assistant",
                skill="legal_drafting",
                intent="generate",
                output_type="text",
            )
        )
    assert calls == []


def test_r11_run_budget_cannot_raise_policy_ceiling():
    provider = OpenAIProvider()
    provider.name = "openai"
    seen = {}

    def fake_run(payload):
        ctx = current_execution_context()
        seen["budget"] = dict(ctx.budget) if ctx else None
        return {"content": "ok", "result": "ok"}

    provider._run_llm_provider_impl = fake_run
    with pytest.raises(BudgetExceededError):
        Agent(provider, policy=RoutingPolicy(max_tokens=10)).run(
            RunRequest("draft this letter with extra words", intent="chat"),
            budget={"max_tokens": 1000},
        )
    assert seen.get("budget") is None or seen["budget"].get("max_tokens") == 10


def test_r11_effective_budget_is_the_minimum_when_call_fits():
    provider = OpenAIProvider()
    provider.name = "openai"
    seen = {}

    def fake_run(payload):
        ctx = current_execution_context()
        seen["budget"] = dict(ctx.budget) if ctx else None
        return {"content": "ok", "result": "ok"}

    provider._run_llm_provider_impl = fake_run
    Agent(provider, policy=RoutingPolicy(max_tokens=10_000)).run(
        RunRequest("hi", intent="chat"),
        budget={"max_tokens": 50_000},
    )
    assert seen["budget"]["max_tokens"] == 10_000


def test_r12_zero_token_budget_blocks_before_transport():
    calls: list[str] = []
    provider = OpenAIProvider()
    provider._run_llm_provider_impl = lambda payload: (
        calls.append(payload["type"])
        or {
            "content": "ok",
            "result": "ok",
        }
    )
    with pytest.raises(BudgetExceededError):
        Agent(provider).run(RunRequest("hi", intent="chat"), budget={"max_tokens": 0})
    assert calls == []


def test_r12_invalid_budget_is_rejected():
    provider = OpenAIProvider()
    with pytest.raises(ValueError, match="max_tokens"):
        Agent(provider).run(
            RunRequest("hi", intent="chat"), budget={"max_tokens": True}
        )


def test_r19_forced_intent_does_not_bypass_required_skill():
    calls: list = []

    def handler(payload):
        if payload.get("type") == "skill_selector":
            return {
                "skill_slug": None,
                "skill_version": None,
                "confidence": 0.95,
            }
        return {"content": "ok", "result": "ok"}

    provider = _ready("allowed", calls, handler)
    result = Agent(provider, registry=_restricted_registry(allow_no_skill=False)).run(
        RunRequest(
            instruction="bonjour",
            assistant_profile="legal_assistant",
            intent="chat",
        )
    )
    assert result.status == "requires_skill_selection"
    assert result.skill is None
    assert all(item[1] != "chat" for item in calls)


def test_r21_instructions_skill_keeps_declared_text_format():
    provider = OpenAIProvider()
    provider.name = "openai"
    seen = []

    def fake_run(payload):
        seen.append((payload.get("type"), payload.get("output_type")))
        if payload.get("type") == "planner":
            return {"intent": "generate", "format": "text", "confidence": 1.0}
        return {"content": "brouillon", "result": "brouillon"}

    provider._run_llm_provider_impl = fake_run
    result = Agent(provider, registry=FilesystemRegistry()).run(
        RunRequest(
            instruction="Prépare un courrier",
            assistant_profile="legal_assistant",
            skill="legal_drafting",
        )
    )
    assert result.status == "completed"
    assert ("generate", "text") in seen
    assert ("generate", "json") not in seen


def test_r22_instructions_skill_requires_input_schema_when_declared():
    registry = InMemoryRegistry()
    registry.publish_skill(
        {
            "schema_version": 1,
            "slug": "needs_input",
            "version": 1,
            "name": "Needs input",
            "description": "Requires a document",
            "mode": "instructions",
            "instructions": ["Use the document."],
            "allowed_actions": ["chat"],
            "required_tools": [],
            "optional_tools": [],
            "output_type": "text",
            "input_schema": {
                "type": "object",
                "properties": {"document": {"type": "string"}},
                "required": ["document"],
                "additionalProperties": False,
            },
        }
    )
    registry.publish_role(
        {
            "schema_version": 1,
            "slug": "assistant",
            "version": 1,
            "name": "Assistant",
            "description": "Aide",
            "instructions": ["Répondre."],
            "allowed_skills": [{"slug": "needs_input", "version": 1}],
        }
    )
    provider = OpenAIProvider()
    calls: list[str] = []
    provider._run_llm_provider_impl = lambda payload: (
        calls.append(payload["type"])
        or {
            "content": "nope",
            "result": "nope",
        }
    )
    result = Agent(provider, registry=registry).run(
        RunRequest(
            instruction="go",
            role="assistant",
            skill="needs_input",
            intent="chat",
        )
    )
    assert result.status == "requires_input"
    assert calls == []


def test_r23_null_skill_choice_is_usable_through_real_dispatch():
    raw = {"skill_slug": None, "skill_version": None, "confidence": 0.95}
    assert SkillSelector().validate(raw, []) == (None, 0.95)
    assert has_usable_llm_response(raw, intent="skill_selector") is True
    provider = OpenAIProvider()
    provider.name = "openai"
    provider._run_llm_provider_impl = lambda payload: dict(raw)
    assert provider.run_llm_provider({"type": "skill_selector"})["confidence"] == 0.95


def test_r23_allow_no_skill_true_continues_without_selector_fallback():
    calls: list[str] = []

    def fake_run(payload):
        calls.append(payload.get("type"))
        if payload.get("type") == "skill_selector":
            return {"skill_slug": None, "skill_version": None, "confidence": 0.95}
        if payload.get("type") == "planner":
            return {"intent": "chat", "format": "text", "confidence": 1.0}
        return {"content": "ok", "result": "ok"}

    provider = OpenAIProvider()
    provider._run_llm_provider_impl = fake_run
    result = Agent(provider, registry=FilesystemRegistry()).run(
        RunRequest(
            instruction="bonjour",
            assistant_profile="legal_assistant",
            skill="auto",
        )
    )
    assert result.status == "completed"
    assert result.skill is None
    assert calls.count("skill_selector") == 1


def test_r24_unknown_selector_slug_is_not_executed():
    calls: list[str] = []

    def fake_run(payload):
        calls.append(payload.get("type"))
        if payload.get("type") == "skill_selector":
            return {
                "skill_slug": "not_allowed",
                "skill_version": 1,
                "confidence": 0.99,
            }
        return {"content": "should-not-run", "result": "should-not-run"}

    provider = OpenAIProvider()
    provider._run_llm_provider_impl = fake_run
    with pytest.raises(Exception):
        Agent(provider, registry=FilesystemRegistry()).run(
            RunRequest(
                instruction="bonjour",
                assistant_profile="legal_assistant",
                skill="auto",
            )
        )
    assert "chat" not in calls
    assert "generate" not in calls


def test_r07_json_request_on_text_only_model_is_refused_before_transport():
    calls: list[str] = []
    provider = OpenAIProvider()
    provider.name = "text-only"
    provider.capabilities = lambda: frozenset({"chat"})  # type: ignore[method-assign]
    provider._run_llm_provider_impl = lambda payload: (
        calls.append(payload["type"])
        or {
            "content": "ok",
            "result": "ok",
        }
    )
    router = Router([provider], RoutingPolicy(allowed_providers={"text-only"}))
    with pytest.raises(UnsupportedCapabilityError):
        router.dispatch({"type": "planner", "instruction": "x"})
    assert calls == []


def test_r29_empty_tool_allowlist_never_calls_the_tool():
    provider = OpenAIProvider()
    called = {"count": 0}

    def lookup(instruction):
        called["count"] += 1
        return {"result": instruction}

    provider.register_tool("lookup", lookup)
    with pytest.raises(PolicyDeniedError, match="Tool not allowed"):
        Agent(provider, policy=RoutingPolicy(allowed_tools=set())).run(
            RunRequest(instruction="find ada", intent="lookup"),
            forced_intent="lookup",
        )
    assert called["count"] == 0


def test_r06_client_cannot_widen_allowed_providers():
    calls: list = []
    blocked = _ready("blocked", calls)
    allowed = _ready("allowed", calls)
    router = Router(
        [blocked, allowed],
        RoutingPolicy(allowed_providers={"allowed"}, retry=True),
    )
    Agent(
        allowed, router=router, policy=router.policy, registry=_restricted_registry()
    ).run(
        RunRequest(
            instruction="Prépare un courrier",
            assistant_profile="legal_assistant",
            skill="legal_drafting",
            intent="generate",
            output_type="text",
        )
    )
    assert all(name != "blocked" for name, *_ in calls)


def test_r03_compare_never_calls_a_provider_outside_the_allowlist(monkeypatch):
    calls: list = []
    blocked = _ready("blocked", calls)
    allowed = _ready("allowed", calls)
    monkeypatch.setattr(
        "aiproviders.fallback.get_providers",
        lambda **kwargs: [blocked, allowed],
    )
    prompt(
        "Prépare un courrier",
        first=False,
        allowed_providers=["allowed"],
        assistant_profile="legal_assistant",
        skill="legal_drafting",
        intent="generate",
        output_type="text",
        registry=_restricted_registry(),
    )
    assert all(name != "blocked" for name, *_ in calls)
    assert any(name == "allowed" for name, *_ in calls)


def test_r08_forced_model_cannot_override_a_required_route():
    calls: list = []
    provider = _ready("allowed", calls)

    class Spec:
        available = True
        capabilities = frozenset({"chat", "structured_json"})
        price = {"currency": "USD"}
        model_id = "route-model"

    provider.get_model_spec = lambda model_id=None: Spec()  # type: ignore[method-assign]
    router = Router(
        [provider],
        RoutingPolicy(
            allowed_providers={"allowed"},
            routes={"chat": Route(model="route-model")},
        ),
    )
    with pytest.raises(UnsupportedCapabilityError, match="Forced model"):
        router.dispatch({"type": "chat", "instruction": "x", "model": "other-model"})
    assert calls == []


def test_r09_fallback_skips_a_forbidden_provider_after_a_key_failure():
    calls: list = []
    blocked = _ready("blocked", calls)
    allowed = _ready("allowed", calls)

    attempts = {"count": 0}

    def fail_first(payload):
        calls.append(("allowed", payload.get("type"), payload.get("output_type")))
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise NoTokenError("temporary key failure")
        return {"content": "ok", "result": "ok"}

    allowed.get_config_indexes = lambda: [1, 2]  # type: ignore[method-assign]
    allowed._run_llm_provider_impl = fail_first
    router = Router(
        [blocked, allowed],
        RoutingPolicy(allowed_providers={"allowed"}, retry=True),
    )
    result = router.dispatch(
        {"type": "chat", "instruction": "hi", "output_type": "text"}
    )
    assert result["content"] == "ok"
    assert all(name != "blocked" for name, *_ in calls)
    assert attempts["count"] == 2


def test_r10_shared_provider_keeps_run_budgets_isolated():
    provider = OpenAIProvider()
    provider.name = "shared"
    seen: list[int] = []
    barrier = threading.Barrier(2)

    def fake_run(payload):
        ctx = current_execution_context()
        seen.append(int(ctx.budget["max_tokens"]))
        barrier.wait(timeout=2)
        return {"content": "ok", "result": "ok"}

    provider._run_llm_provider_impl = fake_run
    errors: list[BaseException] = []

    def run(limit: int) -> None:
        try:
            Agent(provider, policy=RoutingPolicy(max_tokens=limit)).run(
                RunRequest("hi", intent="chat")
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
    assert sorted(seen) == [1000, 2000]


def test_r13_rendered_role_prompt_is_blocked_before_transport():
    provider = OpenAIProvider()
    provider.name = "openai"
    provider._models_cache = [{"id": "gpt-4.1"}]
    calls: list[str] = []

    def fake_complete(messages, **kwargs):
        calls.append("complete")
        return "brouillon", {
            "input_tokens": 1,
            "output_tokens": 1,
            "total_tokens": 2,
            "total_cost": 0.0,
        }

    provider._complete_chat = fake_complete  # type: ignore[method-assign]
    instruction = "hi"
    payload_estimate = estimate_tokens(instruction)
    with pytest.raises(BudgetExceededError):
        Agent(provider, registry=FilesystemRegistry()).run(
            RunRequest(
                instruction=instruction,
                assistant_profile="legal_assistant",
                skill="legal_drafting",
                intent="generate",
                output_type="text",
            ),
            budget={"max_tokens": payload_estimate + 8},
        )
    assert calls == []


def test_r14_next_call_cost_above_remaining_is_refused_before_transport():
    calls: list[str] = []
    provider = OpenAIProvider()
    provider.name = "openai"
    provider._models_cache = [{"id": "gpt-4.1"}]
    provider._run_llm_provider_impl = lambda payload: (
        calls.append(payload["type"])
        or {
            "content": "ok",
            "result": "ok",
            "usage": {
                "input_tokens": 1,
                "output_tokens": 1,
                "total_tokens": 2,
                "total_cost": 0.01,
            },
        }
    )
    with pytest.raises(BudgetExceededError, match="Cost budget"):
        Agent(provider).run(
            RunRequest("hello", intent="chat"),
            budget={"max_cost": 0.0000001},
        )
    assert calls == []


def test_r14_unknown_model_price_is_refused_in_strict_cost_mode():
    calls: list[str] = []
    provider = OpenAIProvider()
    provider.name = "unpriced"
    provider._run_llm_provider_impl = lambda payload: (
        calls.append(payload["type"])
        or {
            "content": "ok",
            "result": "ok",
        }
    )
    with pytest.raises(BudgetExceededError, match="unknown"):
        Agent(provider).run(
            RunRequest("hello", intent="chat"),
            budget={"max_cost": 1.0},
        )
    assert calls == []


def test_r16_expired_deadline_blocks_the_selector():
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


def test_r18_compare_shares_one_global_token_budget(monkeypatch):
    calls: list[str] = []

    def ready(provider, name: str):
        provider.name = name
        provider.is_config_ready = lambda: True
        provider.are_packages_installed = lambda: True

        def fake_run(payload):
            calls.append(name)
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

    first = ready(OpenAIProvider(), "openai")
    second = ready(ScalewayProvider(), "scaleway")
    monkeypatch.setattr(
        "aiproviders.fallback.get_providers",
        lambda **kwargs: [first, second],
    )
    results = prompt(
        "hello",
        first=False,
        intent="chat",
        budget={"max_tokens": 20},
    )
    assert calls == ["openai"]
    assert len(results) == 2
    assert results[1].get("error")


def test_r20_workflow_rejects_an_incompatible_forced_format():
    calls: list = []
    provider = _ready("openai", calls)
    with pytest.raises(PolicyResolutionError, match="Forced format"):
        Agent(provider, registry=FilesystemRegistry()).run(
            RunRequest(
                instruction="Analyse",
                assistant_profile="legal_assistant",
                skill="contract_analysis",
                skill_input={"document": "Contrat fictif"},
                output_type="text",
            )
        )
    assert calls == []


def test_r24_selector_rejects_null_slug_with_a_version():
    raw = {"skill_slug": None, "skill_version": 1, "confidence": 0.9}
    assert has_usable_llm_response(raw, intent="skill_selector") is False
    with pytest.raises(SkillSelectionError):
        SkillSelector().validate(raw, [])


def test_r29_caller_cannot_widen_an_empty_tool_allowlist():
    provider = OpenAIProvider()
    called = {"count": 0}

    def lookup(instruction):
        called["count"] += 1
        return {"result": instruction}

    provider.register_tool("lookup", lookup)
    with pytest.raises(PolicyDeniedError, match="Tool not allowed"):
        Agent(
            provider,
            policy=RoutingPolicy(allowed_tools=set()),
            allowed_tools=["lookup"],
        ).run(
            RunRequest(instruction="find ada", intent="lookup"),
            forced_intent="lookup",
        )
    assert called["count"] == 0


def test_r30_non_idempotent_timeout_is_not_retried():
    provider = OpenAIProvider()
    calls = {"count": 0}

    def pay(instruction):
        calls["count"] += 1
        time.sleep(0.2)
        return {"result": instruction}

    provider.register_tool(
        "pay",
        pay,
        side_effects=True,
        idempotent=False,
        timeout_seconds=0.05,
    )
    context = ExecutionContext(run_id="tool-run", request=RunRequest("pay"))
    with bind_execution_context(context):
        with pytest.raises(ProviderTimeoutError):
            provider.run_tool("pay", "charge")
        with pytest.raises(ValueError, match="non-idempotent"):
            provider.run_tool("pay", "charge")
    assert calls["count"] == 1
    assert any(item.get("status") == "started" for item in context.traces)
