"""Agent loop extracted from the historical prompt() facade."""

from __future__ import annotations

import time
import uuid
from typing import Any

from aiproviders.contracts import (
    ExecutionContext,
    PlanResult,
    RunRequest,
    RunResult,
    StepResult,
)
from aiproviders.exceptions import ProviderTimeoutError
from aiproviders.routing import Router, RoutingPolicy
from aiproviders.runtime import (
    bind_execution_context,
    bind_llm_runner,
    current_llm_runner,
)


class Planner:
    def __init__(self, provider: Any) -> None:
        self.provider = provider

    def plan(
        self,
        instruction: str,
        *,
        conversation: list[dict[str, Any]] | None = None,
        context: dict[str, Any] | None = None,
        tier: str | None = None,
        model: str | None = None,
    ) -> PlanResult:
        raw = self.provider.plan(
            instruction,
            conversation=conversation,
            context=context,
            tier=tier,
            model=model,
        )
        return PlanResult(
            action=str(raw.get("intent") or "chat"),
            format=str(raw.get("format") or "json"),
            confidence=float(raw.get("confidence") or 0.0),
            continue_run=False,
        )


class Executor:
    def __init__(self, provider: Any) -> None:
        self.provider = provider

    def execute(
        self,
        intent: str,
        instruction: str,
        *,
        conversation: list[dict[str, Any]] | None = None,
        context: dict[str, Any] | None = None,
        output_type: str | None = None,
        tier: str | None = None,
        model: str | None = None,
    ) -> StepResult:
        result = self.provider.execute(
            intent=intent,
            instruction=instruction,
            conversation=conversation,
            context=context,
            output_type=output_type,
            tier=tier,
            model=model,
        )
        next_instruction = result.get("next") if isinstance(result, dict) else None
        state_changes = {}
        if isinstance(result, dict) and isinstance(result.get("state"), dict):
            state_changes = dict(result["state"])
        return StepResult(
            result=result,
            state_changes=state_changes,
            next=str(next_instruction) if next_instruction else None,
        )


class Agent:
    """Run planner and executor against one provider, with an optional router."""

    def __init__(
        self,
        provider: Any,
        *,
        planner: Planner | None = None,
        executor: Executor | None = None,
        router: Router | None = None,
        policy: RoutingPolicy | None = None,
    ) -> None:
        self.provider = provider
        self.planner = planner or Planner(provider)
        self.executor = executor or Executor(provider)
        self.router = router
        self.policy = policy or (router.policy if router is not None else None)

    def run(
        self,
        request: RunRequest,
        *,
        max_steps: int = 8,
        budget: dict[str, Any] | None = None,
        forced_intent: str = "",
        forced_format: str = "",
        forced_tier: str = "",
        forced_model: str = "",
    ) -> RunResult:
        context = ExecutionContext(
            run_id=request.request_id or uuid.uuid4().hex,
            request=request,
            budget=dict(budget or {}),
            policy=self.policy,
        )
        if self.policy is not None:
            if self.policy.max_tokens is not None:
                context.budget.setdefault("max_tokens", self.policy.max_tokens)
            if self.policy.max_cost is not None:
                context.budget.setdefault("max_cost", self.policy.max_cost)
        deadline_seconds = context.budget.get("deadline_seconds")
        if deadline_seconds is not None:
            context.deadline = time.monotonic() + float(deadline_seconds)
        runner = self.router or current_llm_runner()
        with bind_execution_context(context):
            if runner is not None:
                with bind_llm_runner(runner):
                    return self._loop(
                        context,
                        request,
                        max_steps=max_steps,
                        forced_intent=forced_intent,
                        forced_format=forced_format,
                        forced_tier=forced_tier or (request.tier or ""),
                        forced_model=forced_model or (request.model or ""),
                    )
            return self._loop(
                context,
                request,
                max_steps=max_steps,
                forced_intent=forced_intent,
                forced_format=forced_format,
                forced_tier=forced_tier or (request.tier or ""),
                forced_model=forced_model or (request.model or ""),
            )

    def _loop(
        self,
        context: ExecutionContext,
        request: RunRequest,
        *,
        max_steps: int,
        forced_intent: str,
        forced_format: str,
        forced_tier: str,
        forced_model: str,
    ) -> RunResult:
        steps: list[dict[str, Any]] = []
        current_instruction = request.instruction
        previous_result: Any = None
        seen_next: set[str] = set()
        last_result: Any = None
        status = "completed"

        for step in range(max_steps):
            self._ensure_run_can_continue(context)
            step_context = dict(request.context or {})
            step_context["state"] = dict(context.state)
            if previous_result is not None:
                step_context["previous_result"] = previous_result

            if forced_intent:
                intent = forced_intent
                output_type = forced_format or self.provider._default_output_type(
                    intent
                )
            else:
                plan = self.planner.plan(
                    current_instruction,
                    conversation=request.conversation,
                    context=step_context,
                    tier=forced_tier or None,
                    model=forced_model or None,
                )
                intent = plan.action
                output_type = forced_format or plan.format

            executed = self.executor.execute(
                intent=intent,
                instruction=current_instruction,
                conversation=request.conversation,
                context=step_context,
                output_type=output_type,
                tier=forced_tier or None,
                model=forced_model or None,
            )
            last_result = executed.result
            previous_result = executed.result
            if executed.state_changes:
                context.state.update(executed.state_changes)
            context.steps.append(executed)
            context.history.append(
                {
                    "intent": intent,
                    "format": output_type,
                    "instruction": current_instruction,
                    "result": executed.result,
                }
            )
            steps.append(
                {
                    "step": step + 1,
                    "intent": intent,
                    "format": output_type,
                    "result": executed.result,
                }
            )

            next_instruction = executed.next
            if not next_instruction:
                usage = context.aggregated_usage()
                return RunResult(
                    result=last_result,
                    state=dict(context.state),
                    traces=list(context.traces),
                    usage=usage,
                    cost=usage.get("total_cost"),
                    status=status,
                    steps=steps,
                    history=list(context.history),
                )
            if next_instruction == current_instruction or next_instruction in seen_next:
                usage = context.aggregated_usage()
                return RunResult(
                    result=last_result,
                    state=dict(context.state),
                    traces=list(context.traces),
                    usage=usage,
                    cost=usage.get("total_cost"),
                    status="repetition",
                    steps=steps,
                    history=list(context.history),
                )
            seen_next.add(next_instruction)
            current_instruction = next_instruction

        usage = context.aggregated_usage()
        return RunResult(
            result=last_result,
            state=dict(context.state),
            traces=list(context.traces),
            usage=usage,
            cost=usage.get("total_cost"),
            status="max_steps",
            steps=steps,
            history=list(context.history),
        )

    def _ensure_run_can_continue(self, context: ExecutionContext) -> None:
        if context.deadline is not None and time.monotonic() > context.deadline:
            raise ProviderTimeoutError("Run deadline exceeded")
