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
from aiproviders.definitions.contracts import DefinitionScope, SkillSpec, thaw_value
from aiproviders.definitions.exceptions import PolicyResolutionError
from aiproviders.definitions.filesystem import FilesystemRegistry
from aiproviders.definitions.resolver import ProfileResolver
from aiproviders.exceptions import NoTokenError, ProviderTimeoutError
from aiproviders.fallback import resolve_allowed_providers
from aiproviders.routing import Route, Router, RoutingPolicy
from aiproviders.runtime import (
    bind_execution_context,
    bind_llm_runner,
    current_llm_runner,
)
from aiproviders.skills.executor import SkillWorkflowExecutor
from aiproviders.skills.selector import SkillSelector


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
        payload = result if isinstance(result, dict) else {"result": result}
        next_instruction = payload.get("next")
        state_changes = {}
        if isinstance(payload.get("state"), dict):
            state_changes = dict(payload["state"])
        return StepResult(
            result=payload,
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
        registry: Any = None,
        definitions_dir: str | None = None,
        allowed_skills: list[str] | None = None,
        allowed_tools: list[str] | None = None,
        skill_selector: SkillSelector | None = None,
    ) -> None:
        self.provider = provider
        self.planner = planner or Planner(provider)
        self.executor = executor or Executor(provider)
        self.router = router
        self.policy = policy or (router.policy if router is not None else None)
        self.registry = registry
        self.definitions_dir = definitions_dir
        self.allowed_skills = allowed_skills
        self.allowed_tools = allowed_tools
        self.skill_selector = skill_selector or SkillSelector()
        self.workflow = SkillWorkflowExecutor()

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
        self._ensure_provider_allowed()
        context = ExecutionContext(
            run_id=request.request_id or uuid.uuid4().hex,
            request=request,
            budget=dict(budget or {}),
            policy=self.policy,
        )
        self._apply_policy_budget(context)
        runner = self.router or current_llm_runner()
        intent = _resolve_option(forced_intent, request.intent, "intent")
        output_type = _resolve_option(forced_format, request.output_type, "output_type")
        tier = _resolve_option(forced_tier, request.tier, "tier")
        model = _resolve_option(forced_model, request.model, "model")
        conversation = (
            request.conversation
            if request.conversation is not None
            else request.messages
        )
        with bind_execution_context(context):
            if _needs_business_resolution(request):
                prepared = self._prepare_business(
                    context,
                    request,
                    conversation=conversation,
                    forced_intent=intent,
                    forced_tier=tier,
                    forced_model=model,
                    max_steps=max_steps,
                )
                if isinstance(prepared, RunResult):
                    return prepared
                max_steps = prepared
            runner = self._effective_runner(runner, context)
            if runner is not None:
                with bind_llm_runner(runner):
                    return self._dispatch(
                        context,
                        request,
                        conversation=conversation,
                        max_steps=max_steps,
                        forced_intent=intent,
                        forced_format=output_type,
                        forced_tier=tier,
                        forced_model=model,
                    )
            return self._dispatch(
                context,
                request,
                conversation=conversation,
                max_steps=max_steps,
                forced_intent=intent,
                forced_format=output_type,
                forced_tier=tier,
                forced_model=model,
            )

    def _dispatch(
        self,
        context: ExecutionContext,
        request: RunRequest,
        *,
        conversation: list[dict[str, Any]] | None,
        max_steps: int,
        forced_intent: str,
        forced_format: str,
        forced_tier: str,
        forced_model: str,
    ) -> RunResult:
        skill = context.selected_skill
        if skill is not None and skill.mode == "workflow":
            return self._run_workflow(
                context,
                request,
                skill,
                conversation=conversation,
                forced_intent=forced_intent,
                forced_format=forced_format,
                forced_tier=forced_tier,
                forced_model=forced_model,
                max_steps=max_steps,
            )
        return self._loop(
            context,
            request,
            conversation=conversation,
            max_steps=max_steps,
            forced_intent=forced_intent,
            forced_format=forced_format,
            forced_tier=forced_tier,
            forced_model=forced_model,
        )

    def _loop(
        self,
        context: ExecutionContext,
        request: RunRequest,
        *,
        conversation: list[dict[str, Any]] | None,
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
        skill = context.selected_skill
        if skill is not None and skill.output_schema is not None:
            context.skill_output_schema = thaw_value(skill.output_schema)

        for step in range(max_steps):
            self._ensure_run_can_continue(context)
            step_context = dict(request.context or {})
            step_context["state"] = dict(context.state)
            if previous_result is not None:
                step_context["previous_result"] = previous_result
            if request.skill_input:
                step_context["skill_input"] = dict(request.skill_input)

            if forced_intent:
                intent = forced_intent
                output_type = forced_format or _default_output(
                    self.provider, intent, skill
                )
            else:
                plan = self.planner.plan(
                    current_instruction,
                    conversation=conversation,
                    context=step_context,
                    tier=forced_tier or None,
                    model=forced_model or None,
                )
                intent = plan.action
                output_type = forced_format or plan.format
            _ensure_intent_allowed(intent, context, self.provider)

            executed = self.executor.execute(
                intent=intent,
                instruction=current_instruction,
                conversation=conversation,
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
                if skill is not None:
                    _validate_skill_output(skill, last_result)
                usage = context.aggregated_usage()
                if _budget_exceeded(context, usage):
                    status = "budget_exhausted"
                return _run_result(context, last_result, steps, status)
            if next_instruction == current_instruction or next_instruction in seen_next:
                return _run_result(context, last_result, steps, "repetition")
            seen_next.add(next_instruction)
            current_instruction = next_instruction

        return _run_result(context, last_result, steps, "max_steps")

    def _prepare_business(
        self,
        context: ExecutionContext,
        request: RunRequest,
        *,
        conversation: list[dict[str, Any]] | None,
        forced_intent: str,
        forced_tier: str,
        forced_model: str,
        max_steps: int,
    ) -> RunResult | int:
        resolver, resolved = self._resolve_request(request, context)
        context.resolved = resolved
        self._apply_resolved_policy(context, resolved)
        early = self._selection_gate(resolved, request, forced_intent)
        if early is not None:
            return _run_result(context, early[0], [], early[1])
        resolved = self._maybe_select_skill(
            resolver,
            resolved,
            request,
            conversation=conversation,
            forced_intent=forced_intent,
            forced_tier=forced_tier,
            forced_model=forced_model,
        )
        context.resolved = resolved
        context.selected_skill = resolved.selected_skill
        self._apply_resolved_policy(context, resolved)
        if resolved.selected_skill is not None:
            context.allowed_actions = resolved.selected_skill.allowed_actions
            missing = self._input_gate(request, resolved.selected_skill)
            if missing is not None:
                return missing_result(context, missing)
        if resolved.max_steps is not None:
            return min(max_steps, resolved.max_steps)
        return max_steps

    def _resolve_request(
        self, request: RunRequest, context: ExecutionContext
    ) -> tuple[ProfileResolver, Any]:
        registry = self._registry_for(request)
        resolver = ProfileResolver(registry)
        budget = context.budget
        resolved = resolver.resolve(
            assistant_profile=request.assistant_profile,
            role=request.role,
            skill=request.skill,
            scope=_scope(request.scope),
            allowed_providers=_policy_providers(self.policy),
            allowed_skills=self.allowed_skills,
            allowed_tools=self.allowed_tools or _policy_tools(self.policy),
            registered_tools=list(getattr(self.provider, "tools", {}) or {}),
            max_tokens=budget.get("max_tokens"),
            max_cost=budget.get("max_cost"),
            deadline_seconds=budget.get("deadline_seconds"),
        )
        return resolver, resolved

    def _registry_for(self, request: RunRequest) -> Any:
        if self.registry is not None:
            return self.registry
        directories = [self.definitions_dir] if self.definitions_dir else None
        return FilesystemRegistry(include_builtin=True, directories=directories)

    def _selection_gate(
        self,
        resolved: Any,
        request: RunRequest,
        forced_intent: str,
    ) -> tuple[Any, str] | None:
        if resolved.selection_mode == "manual" and not request.skill:
            return (
                {
                    "candidates": _candidate_catalog(resolved.candidate_skills),
                },
                "requires_skill_selection",
            )
        if (
            resolved.selection_mode == "auto"
            and not resolved.candidate_skills
            and resolved.profile is not None
            and not resolved.profile.selection.allow_no_skill
        ):
            return ({"reason": "no_authorized_skill"}, "requires_skill_selection")
        if forced_intent and request.skill in (None, "", "none"):
            return None
        return None

    def _maybe_select_skill(
        self,
        resolver: ProfileResolver,
        resolved: Any,
        request: RunRequest,
        *,
        conversation: list[dict[str, Any]] | None,
        forced_intent: str,
        forced_tier: str,
        forced_model: str,
    ) -> Any:
        if resolved.selected_skill is not None:
            return resolved
        if resolved.selection_mode != "auto":
            return resolved
        if forced_intent and request.skill in (None, "", "none"):
            return resolver.bind_skill(
                resolved,
                None,
                selection_mode="none",
                allowed_tools=self.allowed_tools or _policy_tools(self.policy),
            )
        if not resolved.candidate_skills:
            return resolved
        profile = resolved.profile
        min_confidence = 0.0 if profile is None else profile.selection.min_confidence
        allow_no_skill = True if profile is None else profile.selection.allow_no_skill
        skill, confidence = self.skill_selector.select(
            self.provider,
            instruction=request.instruction,
            candidates=resolved.candidate_skills,
            conversation=conversation,
            context=request.context,
            min_confidence=min_confidence,
            allow_no_skill=allow_no_skill,
            tier=forced_tier or "light",
            model=forced_model or None,
        )
        return resolver.bind_skill(
            resolved,
            skill,
            selection_mode="auto" if skill is not None else "none",
            confidence=confidence,
            allowed_tools=self.allowed_tools or _policy_tools(self.policy),
        )

    def _input_gate(
        self, request: RunRequest, skill: SkillSpec
    ) -> dict[str, Any] | None:
        if skill.mode != "workflow":
            if skill.input_schema is not None and request.skill_input is not None:
                self.workflow.validate_input(skill, request.skill_input)
            return None
        missing = self.workflow.missing_inputs(skill, request.skill_input)
        if missing:
            return {"missing": missing, "required": missing}
        self.workflow.validate_input(skill, request.skill_input)
        return None

    def _run_workflow(
        self,
        context: ExecutionContext,
        request: RunRequest,
        skill: SkillSpec,
        *,
        conversation: list[dict[str, Any]] | None,
        forced_intent: str,
        forced_format: str,
        forced_tier: str,
        forced_model: str,
        max_steps: int,
    ) -> RunResult:
        if forced_intent and forced_intent not in skill.allowed_actions:
            raise PolicyResolutionError(
                "Forced action is incompatible with the selected workflow"
            )
        if forced_format and forced_format != skill.output_type:
            raise PolicyResolutionError(
                "Forced format is incompatible with the selected workflow"
            )
        skill_input = self.workflow.validate_input(skill, request.skill_input)
        result, steps, status = self.workflow.run(
            self,
            context,
            skill,
            instruction=request.instruction,
            conversation=conversation,
            skill_input=skill_input,
            forced_tier=forced_tier,
            forced_model=forced_model,
            max_steps=max_steps,
        )
        usage = context.aggregated_usage()
        if status == "completed" and _budget_exceeded(context, usage):
            status = "budget_exhausted"
        return _run_result(context, result, steps, status)

    def _apply_policy_budget(self, context: ExecutionContext) -> None:
        if self.policy is not None:
            if self.policy.max_tokens is not None:
                context.budget.setdefault("max_tokens", self.policy.max_tokens)
            if self.policy.max_cost is not None:
                context.budget.setdefault("max_cost", self.policy.max_cost)
        deadline_seconds = context.budget.get("deadline_seconds")
        if deadline_seconds is not None:
            context.deadline = time.monotonic() + float(deadline_seconds)

    def _apply_resolved_policy(self, context: ExecutionContext, resolved: Any) -> None:
        policy = _policy_from_resolved(self.policy, resolved)
        context.policy = policy
        self._ensure_resolved_provider(resolved)
        if resolved.max_tokens is not None:
            current = context.budget.get("max_tokens")
            context.budget["max_tokens"] = (
                resolved.max_tokens
                if current is None
                else min(int(current), int(resolved.max_tokens))
            )
        if resolved.max_cost is not None:
            current = context.budget.get("max_cost")
            context.budget["max_cost"] = (
                resolved.max_cost
                if current is None
                else min(float(current), float(resolved.max_cost))
            )
        if resolved.deadline_seconds is not None:
            deadline = time.monotonic() + float(resolved.deadline_seconds)
            context.deadline = (
                deadline
                if context.deadline is None
                else min(context.deadline, deadline)
            )

    def _effective_runner(self, runner: Any, context: ExecutionContext) -> Any:
        policy = context.policy
        if not isinstance(policy, RoutingPolicy):
            return runner
        if isinstance(runner, Router):
            return Router(runner.providers, _merge_router_policy(runner.policy, policy))
        if self.router is not None:
            return self.router
        if policy.allowed_providers is None and not policy.routes:
            return runner
        return runner

    def _ensure_provider_allowed(self) -> None:
        allowed = resolve_allowed_providers(None)
        if self.policy is not None and self.policy.allowed_providers is not None:
            policy_allowed = set(self.policy.allowed_providers)
            allowed = policy_allowed if allowed is None else (allowed & policy_allowed)
        if allowed is None:
            return
        name = str(getattr(self.provider, "name", "") or "")
        if name not in allowed:
            raise NoTokenError("No allowed AI provider is available.")

    def _ensure_resolved_provider(self, resolved: Any) -> None:
        allowed = resolved.allowed_providers
        if allowed is None:
            return
        runner = self.router or current_llm_runner()
        if isinstance(runner, Router):
            return
        name = str(getattr(self.provider, "name", "") or "")
        if name not in allowed:
            raise NoTokenError("No allowed AI provider is available.")

    def _ensure_run_can_continue(self, context: ExecutionContext) -> None:
        if context.deadline is not None and time.monotonic() > context.deadline:
            raise ProviderTimeoutError("Run deadline exceeded")


def missing_result(context: ExecutionContext, missing: dict[str, Any]) -> RunResult:
    return _run_result(context, missing, [], "requires_input")


def _run_result(
    context: ExecutionContext,
    result: Any,
    steps: list[dict[str, Any]],
    status: str,
) -> RunResult:
    usage = context.aggregated_usage()
    resolved = context.resolved
    payload = RunResult(
        result=result,
        state=dict(context.state),
        traces=list(context.traces),
        usage=usage,
        cost=usage.get("total_cost"),
        status=status,
        steps=steps,
        history=list(context.history),
    )
    if resolved is None:
        return payload
    payload.assistant_profile = _ref_payload(
        resolved.profile_ref, resolved.profile_digest
    )
    payload.role = _ref_payload(resolved.role_ref, resolved.role_digest)
    if resolved.selected_skill is not None:
        payload.skill = _ref_payload(
            resolved.selected_skill.ref, resolved.selected_skill_digest
        )
    payload.skill_selection = {
        "mode": resolved.selection_mode,
        "confidence": resolved.selection_confidence,
    }
    return payload


def _ref_payload(ref: Any, digest: str | None) -> dict[str, Any] | None:
    if ref is None:
        return None
    return {"slug": ref.slug, "version": ref.version, "digest": digest}


def _needs_business_resolution(request: RunRequest) -> bool:
    return bool(request.assistant_profile or request.role or request.skill)


def _scope(value: Any) -> DefinitionScope | None:
    if value is None or isinstance(value, DefinitionScope):
        return value
    if isinstance(value, str):
        return DefinitionScope(namespace=value)
    raise PolicyResolutionError("Invalid definition scope")


def _policy_providers(policy: RoutingPolicy | None) -> list[str] | None:
    if policy is None or policy.allowed_providers is None:
        return None
    return list(policy.allowed_providers)


def _policy_tools(policy: RoutingPolicy | None) -> list[str] | None:
    if policy is None or policy.allowed_tools is None:
        return None
    return list(policy.allowed_tools)


def _policy_from_resolved(
    current: RoutingPolicy | None, resolved: Any
) -> RoutingPolicy:
    base = current or RoutingPolicy()
    allowed = base.allowed_providers
    if resolved.allowed_providers is not None:
        allowed = (
            set(resolved.allowed_providers)
            if allowed is None
            else set(allowed) & set(resolved.allowed_providers)
        )
    tools = base.allowed_tools
    if resolved.allowed_tools is not None:
        tools = (
            set(resolved.allowed_tools)
            if tools is None
            else set(tools) & set(resolved.allowed_tools)
        )
    routes = dict(base.routes)
    profile = resolved.profile
    if profile is not None:
        for name, route in profile.routing.routes.items():
            routes.setdefault(name, _route_from_mapping(route))
    return RoutingPolicy(
        allowed_providers=allowed,
        allowed_tools=tools,
        routes=routes,
        max_tokens=resolved.max_tokens or base.max_tokens,
        max_cost=resolved.max_cost if resolved.max_cost is not None else base.max_cost,
        retry=base.retry,
        max_attempts=profile.routing.max_attempts
        if profile is not None and profile.routing.max_attempts is not None
        else base.max_attempts,
    )


def _route_from_mapping(route: Any) -> Route:
    requires = route.get("requires") or ()
    return Route(
        tier=route.get("tier"),
        provider=route.get("provider"),
        model=route.get("model"),
        requires=frozenset(str(item) for item in requires),
    )


def _merge_router_policy(current: RoutingPolicy, extra: RoutingPolicy) -> RoutingPolicy:
    allowed = current.allowed_providers
    if extra.allowed_providers is not None:
        allowed = (
            set(extra.allowed_providers)
            if allowed is None
            else set(allowed) & set(extra.allowed_providers)
        )
    tools = current.allowed_tools
    if extra.allowed_tools is not None:
        tools = (
            set(extra.allowed_tools)
            if tools is None
            else set(tools) & set(extra.allowed_tools)
        )
    routes = dict(current.routes)
    routes.update(extra.routes)
    return RoutingPolicy(
        allowed_providers=allowed,
        allowed_tools=tools,
        routes=routes,
        max_tokens=extra.max_tokens or current.max_tokens,
        max_cost=extra.max_cost if extra.max_cost is not None else current.max_cost,
        retry=current.retry,
        max_attempts=extra.max_attempts or current.max_attempts,
    )


def _candidate_catalog(skills: tuple[SkillSpec, ...]) -> list[dict[str, Any]]:
    return [
        {
            "slug": item.slug,
            "version": item.version,
            "name": item.name,
            "description": item.description,
        }
        for item in skills
    ]


def _default_output(provider: Any, intent: str, skill: SkillSpec | None) -> str:
    if skill is not None and skill.mode == "instructions":
        return skill.output_type
    return provider._default_output_type(intent)


def _ensure_intent_allowed(
    intent: str, context: ExecutionContext, provider: Any
) -> None:
    allowed = context.allowed_actions
    if allowed is None:
        return
    tools = set()
    policy = context.policy
    if policy is not None and getattr(policy, "allowed_tools", None) is not None:
        tools = set(policy.allowed_tools)
    elif hasattr(provider, "tools"):
        tools = set(provider.tools)
    if intent in allowed or intent in tools:
        return
    raise PolicyResolutionError(f"Action {intent!r} is not allowed for this skill")


def _validate_skill_output(skill: SkillSpec, result: Any) -> None:
    if skill.output_schema is None or not isinstance(result, dict):
        return
    from aiproviders.definitions.contracts import thaw_value
    from aiproviders.schema import validate_json_schema

    payload = {
        key: value for key, value in result.items() if key not in {"usage", "next"}
    }
    validate_json_schema(payload, thaw_value(skill.output_schema))


def _resolve_option(forced: str, requested: str | None, label: str) -> str:
    forced_value = str(forced or "").strip()
    requested_value = str(requested or "").strip()
    if forced_value and requested_value and forced_value != requested_value:
        raise ValueError(f"Conflicting {label}: {forced_value} != {requested_value}")
    return forced_value or requested_value


def _budget_exceeded(context: ExecutionContext, usage: dict[str, Any]) -> bool:
    max_tokens = context.budget.get("max_tokens")
    if max_tokens is not None and int(usage.get("total_tokens") or 0) > int(max_tokens):
        return True
    max_cost = context.budget.get("max_cost")
    if max_cost is None:
        return False
    cost = usage.get("total_cost")
    return cost is not None and float(cost) > float(max_cost)
