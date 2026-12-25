"""Explicit run, routing, and transport contracts."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class RunRequest:
    instruction: str
    conversation: list[dict[str, Any]] | None = None
    messages: list[dict[str, Any]] | None = None
    intent: str | None = None
    model: str | None = None
    tier: str | None = None
    output_type: str | None = None
    context: dict[str, Any] | None = None
    request_id: str | None = None
    assistant_profile: str | None = None
    role: str | None = None
    skill: str | None = None
    skill_input: dict[str, Any] | None = None
    scope: Any = None


@dataclass
class ModelSpec:
    provider_id: str
    model_id: str
    tiers: tuple[str, ...] = ()
    capabilities: frozenset[str] = field(default_factory=frozenset)
    context_window: int | None = None
    max_output_tokens: int | None = None
    available: bool = True
    price: dict[str, Any] | None = None


@dataclass(frozen=True)
class LLMRequest:
    model: str
    messages: list[dict[str, str]]
    schema: dict[str, Any] | None = None
    schema_name: str = "Response"
    max_output_tokens: int | None = None
    transport: dict[str, Any] = field(default_factory=dict)


@dataclass
class LLMResponse:
    content: str
    provider: str
    model: str
    validated: dict[str, Any] | list[Any] | None = None
    usage: dict[str, Any] | None = None
    finish_reason: str | None = None
    error: str | None = None


@dataclass
class PlanResult:
    action: str
    format: str = "json"
    kind: str = "action"
    parameters: dict[str, Any] = field(default_factory=dict)
    confidence: float = 0.0
    required_capabilities: frozenset[str] = field(default_factory=frozenset)
    continue_run: bool = False


@dataclass
class StepResult:
    result: Any
    state_changes: dict[str, Any] = field(default_factory=dict)
    next: str | None = None
    status: str = "done"
    call_refs: list[str] = field(default_factory=list)
    skill_step_id: str | None = None


@dataclass
class RunResult:
    result: Any
    state: dict[str, Any] = field(default_factory=dict)
    traces: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    cost: float | None = None
    status: str = "completed"
    steps: list[dict[str, Any]] = field(default_factory=list)
    history: list[dict[str, Any]] = field(default_factory=list)
    assistant_profile: dict[str, Any] | None = None
    role: dict[str, Any] | None = None
    skill: dict[str, Any] | None = None
    skill_selection: dict[str, Any] | None = None

    def as_prompt_payload(self) -> dict[str, Any]:
        """Return the historical prompt() dictionary."""
        payload = {
            "result": self.result,
            "steps": self.steps,
            "memory": {"history": self.history, "state": self.state},
            "usage": self.usage,
            "traces": self.traces,
            "status": self.status,
        }
        if self.assistant_profile is not None:
            payload["assistant_profile"] = self.assistant_profile
        if self.role is not None:
            payload["role"] = self.role
        if self.skill is not None:
            payload["skill"] = self.skill
        if self.skill_selection is not None:
            payload["skill_selection"] = self.skill_selection
        return payload


@dataclass
class ExecutionContext:
    run_id: str
    request: RunRequest
    state: dict[str, Any] = field(default_factory=dict)
    steps: list[StepResult] = field(default_factory=list)
    traces: list[dict[str, Any]] = field(default_factory=list)
    history: list[dict[str, Any]] = field(default_factory=list)
    usages: list[dict[str, Any]] = field(default_factory=list)
    attempts: list[dict[str, Any]] = field(default_factory=list)
    budget: dict[str, Any] = field(default_factory=dict)
    deadline: float | None = None
    policy: Any = None
    tool_calls: set[tuple[str, str]] = field(default_factory=set)
    last_model: str | None = None
    last_tier: str | None = None
    reserved_input_tokens: int = 0
    resolved: Any = None
    selected_skill: Any = None
    skill_step: Any = None
    skill_output_schema: dict[str, Any] | None = None
    allowed_actions: tuple[str, ...] | None = None
    started_at: float | None = None
    history_through_seq: int | None = None
    estimated_usage: list[dict[str, Any]] = field(default_factory=list)
    reservations: list[dict[str, Any]] = field(default_factory=list)
    output_cap: int | None = None
    budget_exhausted: bool = False
    unknown_usage: bool = False

    def record_usage(self, usage: dict[str, Any] | None, *, intent: str) -> None:
        if not usage:
            return
        self.usages.append({"intent": intent, **usage})

    def record_trace(self, event: dict[str, Any]) -> None:
        payload = {"order": len(self.traces) + 1, **event}
        self.traces.append(payload)

    def aggregated_usage(self) -> dict[str, Any]:
        input_tokens = 0
        output_tokens = 0
        total_tokens = 0
        steps: list[dict[str, Any]] = []
        known_cost = True
        cost_sum = 0.0
        for item in self.usages:
            inp = int(item.get("input_tokens") or item.get("prompt_tokens") or 0)
            out = int(item.get("output_tokens") or item.get("completion_tokens") or 0)
            total = int(item.get("total_tokens") or (inp + out))
            cost = item.get("total_cost")
            input_tokens += inp
            output_tokens += out
            total_tokens += total
            if cost is None:
                known_cost = False
            else:
                cost_sum += float(cost)
            steps.append(
                {
                    "intent": item.get("intent", "request"),
                    "input_tokens": inp,
                    "output_tokens": out,
                    "total_tokens": total,
                    "cost": cost,
                }
            )
        return {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": total_tokens,
            "total_cost": cost_sum if known_cost and self.usages else None,
            "steps": steps,
        }


class ProviderAdapter(Protocol):
    def complete(self, request: LLMRequest) -> LLMResponse: ...


class TraceSink(Protocol):
    def record(self, event: dict[str, Any]) -> None: ...


class MemoryStore(Protocol):
    def get_conversation(self, conversation_id: str, scope: Any) -> Any: ...

    def append_message(
        self, conversation_id: str, message: dict[str, Any], *, scope: Any
    ) -> None: ...

    def load_messages(
        self,
        conversation_id: str,
        *,
        after_seq: int | None = None,
        through_seq: int | None = None,
        scope: Any,
    ) -> list[dict[str, Any]]: ...

    def latest_summary(self, conversation_id: str, *, scope: Any) -> Any: ...

    def save_summary(
        self, summary: dict[str, Any], *, expected_version: int, scope: Any
    ) -> None: ...
