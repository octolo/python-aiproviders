"""Agent loop extracted from the historical prompt() facade."""

from __future__ import annotations

import time
import uuid
from contextlib import nullcontext
from typing import Any

from aiproviders.contracts import (
    ExecutionContext,
    PlanResult,
    RunRequest,
    RunResult,
    StepResult,
)
from aiproviders.definitions.contracts import DefinitionScope, SkillSpec, thaw_value
from aiproviders.definitions.exceptions import (
    PolicyResolutionError,
    SkillSelectionError,
)
from aiproviders.definitions.filesystem import FilesystemRegistry
from aiproviders.definitions.resolver import ProfileResolver
from aiproviders.exceptions import (
    BudgetExceededError,
    PolicyDeniedError,
    ProviderTimeoutError,
    UnsupportedCapabilityError,
)
from aiproviders.fallback import resolve_allowed_providers
from aiproviders.policy import copy_allowlist, parse_limit, strictest_limit
from aiproviders.routing import (
    Route,
    Router,
    RoutingPolicy,
    apply_env_allowlist,
    merge_policies,
    validate_routing_policy,
)
from aiproviders.runtime import (
    bind_execution_context,
    bind_llm_runner,
    current_execution_context,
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
        inherited = current_llm_runner()
        runner = self.router or inherited
        effective = self._resolve_run_policy(runner)
        self._ensure_provider_allowed(effective)
        context = ExecutionContext(
            run_id=request.request_id or uuid.uuid4().hex,
            request=request,
            budget=_validated_budget(budget),
            policy=effective,
            started_at=time.monotonic(),
        )
        self._apply_policy_budget(context)
        max_steps = _effective_max_steps(max_steps, context.budget)
        if context.budget.get("max_attempts") == 0 or (
            isinstance(effective, RoutingPolicy) and effective.max_attempts == 0
        ):
            raise PolicyDeniedError("No allowed AI provider is available.")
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
            resolver = None
            resolved = None
            if _needs_business_resolution(request):
                resolver, resolved = self._resolve_request(request, context)
                context.resolved = resolved
                self._apply_resolved_policy(context, resolved)
            runner = self._effective_runner(runner, context)
            bind = bind_llm_runner(runner) if runner is not None else nullcontext()
            with bind:
                if max_steps <= 0:
                    return _run_result(context, None, [], "max_steps")
                if resolved is not None and resolver is not None:
                    prepared = self._prepare_business(
                        context,
                        request,
                        resolver,
                        resolved,
                        conversation=conversation,
                        forced_intent=intent,
                        forced_format=output_type,
                        forced_tier=tier,
                        forced_model=model,
                        max_steps=max_steps,
                    )
                    if isinstance(prepared, RunResult):
                        return prepared
                    max_steps = prepared
                self._ensure_direct_provider(context, model=model, tier=tier)
                try:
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
                except BudgetExceededError:
                    raise
                except (ProviderTimeoutError, TimeoutError):
                    if context.usages:
                        return _run_result(context, None, [], "failed")
                    raise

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
                output_type = _effective_output(
                    self.provider, intent, skill, forced_format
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
                output_type = _effective_output(
                    self.provider, intent, skill, forced_format or plan.format
                )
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
        resolver: ProfileResolver,
        resolved: Any,
        *,
        conversation: list[dict[str, Any]] | None,
        forced_intent: str,
        forced_format: str,
        forced_tier: str,
        forced_model: str,
        max_steps: int,
    ) -> RunResult | int:
        if max_steps <= 0:
            return _run_result(context, None, [], "max_steps")
        early = self._selection_gate(resolved, request)
        if early is not None:
            return _run_result(context, early[0], [], early[1])
        resolved = self._maybe_select_skill(
            resolver,
            resolved,
            request,
            conversation=conversation,
            forced_tier=forced_tier,
            forced_model=forced_model,
        )
        context.resolved = resolved
        context.selected_skill = resolved.selected_skill
        self._apply_resolved_policy(context, resolved)
        missing_skill = self._required_skill_gate(resolved)
        if missing_skill is not None:
            return _run_result(context, missing_skill[0], [], missing_skill[1])
        if resolved.selected_skill is not None:
            context.allowed_actions = resolved.selected_skill.allowed_actions
            _ensure_skill_contract(
                resolved.selected_skill, forced_intent, forced_format
            )
            missing = self._input_gate(request, resolved.selected_skill)
            if missing is not None:
                return missing_result(context, missing)
            if resolved.selected_skill.mode == "workflow":
                self._ensure_workflow_routes(context, resolved.selected_skill)
        steps_limit = max_steps
        if resolved.max_steps is not None:
            steps_limit = min(max_steps, int(resolved.max_steps))
        if steps_limit <= 0:
            return _run_result(context, None, [], "max_steps")
        return steps_limit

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
            allowed_providers=_policy_providers(context.policy or self.policy),
            allowed_skills=self.allowed_skills,
            allowed_tools=_effective_tools(
                self.allowed_tools, context.policy or self.policy
            ),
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
    ) -> tuple[Any, str] | None:
        requested = str(request.skill or "").strip()
        if resolved.selection_mode == "manual" and requested in {"", "auto"}:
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
        return None

    def _required_skill_gate(self, resolved: Any) -> tuple[Any, str] | None:
        profile = resolved.profile
        if profile is None or profile.selection.allow_no_skill:
            return None
        if resolved.selected_skill is not None:
            return None
        return (
            {"candidates": _candidate_catalog(resolved.candidate_skills)},
            "requires_skill_selection",
        )

    def _maybe_select_skill(
        self,
        resolver: ProfileResolver,
        resolved: Any,
        request: RunRequest,
        *,
        conversation: list[dict[str, Any]] | None,
        forced_tier: str,
        forced_model: str,
    ) -> Any:
        if resolved.selected_skill is not None:
            return resolved
        if resolved.selection_mode != "auto":
            return resolved
        if not resolved.candidate_skills:
            return resolved
        profile = resolved.profile
        min_confidence = 0.0 if profile is None else profile.selection.min_confidence
        allow_no_skill = True if profile is None else profile.selection.allow_no_skill
        try:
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
        except SkillSelectionError:
            if allow_no_skill:
                raise
            return resolver.bind_skill(
                resolved,
                None,
                selection_mode="auto",
                allowed_tools=_effective_tools(
                    self.allowed_tools, _active_policy(self)
                ),
            )
        return resolver.bind_skill(
            resolved,
            skill,
            selection_mode="auto" if skill is not None else "none",
            confidence=confidence,
            allowed_tools=_effective_tools(self.allowed_tools, _active_policy(self)),
        )

    def _input_gate(
        self, request: RunRequest, skill: SkillSpec
    ) -> dict[str, Any] | None:
        missing = self.workflow.missing_inputs(skill, request.skill_input)
        if missing:
            return {"missing": missing, "required": missing}
        if skill.input_schema is not None:
            self.workflow.validate_input(skill, request.skill_input)
        elif skill.mode == "workflow":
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

    def _resolve_run_policy(self, runner: Any) -> RoutingPolicy:
        sources: list[RoutingPolicy | None] = [
            validate_routing_policy(self.policy),
        ]
        if isinstance(self.router, Router):
            sources.append(self.router.policy)
        if isinstance(runner, Router):
            sources.append(runner.policy)
        inherited_context = current_execution_context()
        if inherited_context is not None and isinstance(
            inherited_context.policy, RoutingPolicy
        ):
            sources.append(inherited_context.policy)
        effective = apply_env_allowlist(merge_policies(*sources))
        if self.allowed_tools is not None:
            effective.allowed_tools = intersect_tool_sets(
                effective.allowed_tools, self.allowed_tools
            )
        if effective.allowed_providers is not None and not effective.allowed_providers:
            raise PolicyDeniedError("No allowed AI provider is available.")
        return effective

    def _apply_policy_budget(self, context: ExecutionContext) -> None:
        policy = context.policy if isinstance(context.policy, RoutingPolicy) else None
        inherited = current_execution_context()
        if inherited is not None and inherited is not context:
            for key in (
                "max_tokens",
                "max_cost",
                "max_output_tokens",
                "max_steps",
                "max_attempts",
                "deadline_seconds",
            ):
                if inherited.budget.get(key) is not None:
                    context.budget[key] = strictest_limit(
                        context.budget.get(key), inherited.budget.get(key)
                    )
            if inherited.deadline is not None:
                context.deadline = inherited.deadline
        if policy is not None:
            context.budget["max_tokens"] = strictest_limit(
                context.budget.get("max_tokens"), policy.max_tokens
            )
            context.budget["max_cost"] = strictest_limit(
                context.budget.get("max_cost"), policy.max_cost
            )
            context.budget["max_output_tokens"] = strictest_limit(
                context.budget.get("max_output_tokens"),
                policy.max_output_tokens,
            )
            if policy.max_attempts is not None:
                context.budget["max_attempts"] = strictest_limit(
                    context.budget.get("max_attempts"), policy.max_attempts
                )
            if context.budget.get("max_attempts") is not None:
                policy.max_attempts = int(context.budget["max_attempts"])
            if context.budget.get("max_tokens") is None:
                context.budget.pop("max_tokens", None)
            if context.budget.get("max_cost") is None:
                context.budget.pop("max_cost", None)
        deadline_seconds = context.budget.get("deadline_seconds")
        started = context.started_at or time.monotonic()
        if deadline_seconds is not None:
            deadline = started + float(deadline_seconds)
            context.deadline = (
                deadline
                if context.deadline is None
                else min(context.deadline, deadline)
            )

    def _apply_resolved_policy(self, context: ExecutionContext, resolved: Any) -> None:
        policy = apply_env_allowlist(
            _policy_from_resolved(context.policy or self.policy, resolved)
        )
        if self.allowed_tools is not None:
            policy.allowed_tools = intersect_tool_sets(
                policy.allowed_tools, self.allowed_tools
            )
        context.policy = policy
        self._ensure_resolved_provider(resolved)
        context.budget["max_tokens"] = strictest_limit(
            context.budget.get("max_tokens"), resolved.max_tokens, policy.max_tokens
        )
        context.budget["max_cost"] = strictest_limit(
            context.budget.get("max_cost"), resolved.max_cost, policy.max_cost
        )
        if context.budget.get("max_tokens") is None:
            context.budget.pop("max_tokens", None)
        if context.budget.get("max_cost") is None:
            context.budget.pop("max_cost", None)
        started = context.started_at or time.monotonic()
        if resolved.deadline_seconds is not None:
            deadline = started + float(resolved.deadline_seconds)
            context.deadline = (
                deadline
                if context.deadline is None
                else min(context.deadline, deadline)
            )
        if resolved.max_steps is not None:
            context.budget["max_steps"] = strictest_limit(
                context.budget.get("max_steps"), resolved.max_steps
            )

    def _effective_runner(self, runner: Any, context: ExecutionContext) -> Any:
        policy = context.policy
        if not isinstance(policy, RoutingPolicy):
            policy = apply_env_allowlist(RoutingPolicy())
        if isinstance(runner, Router):
            return Router(
                list(runner.providers),
                merge_policies(runner.policy, policy),
                parent=runner,
            )
        if self.router is not None:
            return Router(
                list(getattr(self.router, "providers", [self.provider])),
                merge_policies(self.router.policy, policy),
            )
        needs_router = (
            policy.allowed_providers is not None
            or policy.allowed_tools is not None
            or bool(policy.routes)
            or policy.max_attempts is not None
        )
        if not needs_router:
            return runner
        return Router(
            [self.provider],
            merge_policies(RoutingPolicy(), policy),
        )

    def _ensure_provider_allowed(self, policy: RoutingPolicy | None = None) -> None:
        allowed = resolve_allowed_providers(None)
        effective = policy or self.policy
        if effective is not None and effective.allowed_providers is not None:
            policy_allowed = set(effective.allowed_providers)
            allowed = policy_allowed if allowed is None else (allowed & policy_allowed)
        if allowed is None:
            return
        if isinstance(self.router, Router) or isinstance(current_llm_runner(), Router):
            return
        name = str(getattr(self.provider, "name", "") or "")
        if name not in allowed:
            raise PolicyDeniedError("No allowed AI provider is available.")

    def _ensure_resolved_provider(self, resolved: Any) -> None:
        allowed = resolved.allowed_providers
        if allowed is None:
            return
        runner = self.router or current_llm_runner()
        if isinstance(runner, Router):
            return
        name = str(getattr(self.provider, "name", "") or "")
        if name not in allowed:
            raise PolicyDeniedError("No allowed AI provider is available.")

    def _ensure_direct_provider(
        self,
        context: ExecutionContext,
        *,
        model: str,
        tier: str,
    ) -> None:
        runner = current_llm_runner()
        policy = context.policy
        if isinstance(runner, Router) or not isinstance(policy, RoutingPolicy):
            return
        name = str(getattr(self.provider, "name", "") or "")
        if (
            policy.allowed_providers is not None
            and name not in policy.allowed_providers
        ):
            raise PolicyDeniedError("No allowed AI provider is available.")
        for route in policy.routes.values():
            if route.provider and route.provider != name:
                raise PolicyDeniedError(
                    "Required route provider is not available on this host"
                )
            if route.model and model and model != route.model:
                raise UnsupportedCapabilityError(
                    "Forced model is incompatible with the required route"
                )
            if route.tier and tier and tier != route.tier:
                raise UnsupportedCapabilityError(
                    "Forced tier is incompatible with the required route"
                )

    def _ensure_workflow_routes(
        self, context: ExecutionContext, skill: SkillSpec
    ) -> None:
        policy = context.policy
        runner = current_llm_runner()
        if not isinstance(policy, RoutingPolicy):
            return
        providers = (
            list(runner.providers) if isinstance(runner, Router) else [self.provider]
        )
        probe = runner if isinstance(runner, Router) else Router(providers, policy)
        for step in skill.steps:
            payload = {
                "type": step.action,
                "output_type": step.output_type,
                "tier": step.tier,
            }
            try:
                probe._candidates(policy.routes.get(step.action, Route()), payload)
            except (PolicyDeniedError, UnsupportedCapabilityError) as exc:
                raise PolicyResolutionError(
                    "A required workflow step has no compatible route"
                ) from exc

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
    if status == "completed" and (
        context.budget_exhausted or _budget_exceeded(context, usage)
    ):
        status = "budget_exhausted"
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
        profile_routes = {
            name: _route_from_mapping(route)
            for name, route in profile.routing.routes.items()
        }
        routes = merge_policies(
            RoutingPolicy(routes=routes),
            RoutingPolicy(routes=profile_routes),
        ).routes
    return RoutingPolicy(
        allowed_providers=allowed,
        allowed_tools=tools,
        routes=routes,
        max_tokens=strictest_limit(resolved.max_tokens, base.max_tokens),
        max_cost=strictest_limit(resolved.max_cost, base.max_cost),
        max_output_tokens=base.max_output_tokens,
        retry=base.retry,
        max_attempts=strictest_limit(
            None if profile is None else profile.routing.max_attempts,
            base.max_attempts,
        ),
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
    return merge_policies(current, extra)


def intersect_tool_sets(
    current: set[str] | None, extra: list[str] | set[str] | None
) -> set[str] | None:
    if extra is None:
        return copy_allowlist(current)
    requested = {str(item) for item in extra}
    if current is None:
        return requested
    return set(current) & requested


def _active_policy(agent: Agent) -> RoutingPolicy | None:
    context = current_execution_context()
    if context is not None and isinstance(context.policy, RoutingPolicy):
        return context.policy
    return agent.policy


def _effective_max_steps(max_steps: int, budget: dict[str, Any]) -> int:
    parsed = parse_limit(max_steps, integer=True, label="max_steps")
    steps = 0 if parsed is None else int(parsed)
    if budget.get("max_steps") is not None:
        steps = int(strictest_limit(steps, budget.get("max_steps")))
    return steps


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


def _effective_output(
    provider: Any,
    intent: str,
    skill: SkillSpec | None,
    requested: str,
) -> str:
    if skill is not None and skill.mode == "instructions":
        if requested and requested != skill.output_type:
            raise PolicyResolutionError(
                "Forced format is incompatible with the selected skill"
            )
        return skill.output_type
    if requested:
        return requested
    return provider._default_output_type(intent)


def _ensure_skill_contract(
    skill: SkillSpec, forced_intent: str, forced_format: str
) -> None:
    if forced_intent and forced_intent not in skill.allowed_actions:
        raise PolicyResolutionError(
            f"Action {forced_intent!r} is not allowed for this skill"
        )
    if (
        skill.mode == "instructions"
        and forced_format
        and forced_format != skill.output_type
    ):
        raise PolicyResolutionError(
            "Forced format is incompatible with the selected skill"
        )


def _effective_tools(
    allowed_tools: list[str] | None, policy: RoutingPolicy | None
) -> list[str] | None:
    policy_tools = _policy_tools(policy)
    if allowed_tools is None:
        return policy_tools
    requested = {str(item) for item in allowed_tools}
    if policy_tools is None:
        return sorted(requested)
    return sorted(requested & set(policy_tools))


def _validated_budget(budget: dict[str, Any] | None) -> dict[str, Any]:
    raw = dict(budget or {})
    parsed: dict[str, Any] = {}
    if "max_tokens" in raw:
        parsed["max_tokens"] = parse_limit(
            raw.get("max_tokens"), integer=True, label="max_tokens"
        )
    if "max_output_tokens" in raw:
        parsed["max_output_tokens"] = parse_limit(
            raw.get("max_output_tokens"), integer=True, label="max_output_tokens"
        )
    if "max_cost" in raw:
        parsed["max_cost"] = parse_limit(raw.get("max_cost"), label="max_cost")
    if "max_steps" in raw:
        parsed["max_steps"] = parse_limit(
            raw.get("max_steps"), integer=True, label="max_steps"
        )
    if "max_attempts" in raw:
        parsed["max_attempts"] = parse_limit(
            raw.get("max_attempts"), integer=True, label="max_attempts"
        )
    if "deadline_seconds" in raw:
        parsed["deadline_seconds"] = parse_limit(
            raw.get("deadline_seconds"), label="deadline_seconds"
        )
    for key, value in raw.items():
        if key not in parsed:
            parsed[key] = value
    return {key: value for key, value in parsed.items() if value is not None}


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
    if skill.output_schema is None:
        return
    from aiproviders.definitions.contracts import thaw_value
    from aiproviders.schema import validate_json_schema

    if not isinstance(result, dict):
        raise PolicyResolutionError("Skill output does not match the required schema")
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
    max_output = context.budget.get("max_output_tokens")
    if max_output is not None:
        for step in usage.get("steps") or []:
            if int(step.get("output_tokens") or 0) > int(max_output):
                return True
    max_cost = context.budget.get("max_cost")
    if max_cost is None:
        return False
    cost = usage.get("total_cost")
    return cost is not None and float(cost) > float(max_cost)
