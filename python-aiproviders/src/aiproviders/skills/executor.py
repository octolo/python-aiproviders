"""Run a workflow skill as a server-ordered sequence of actions."""

from __future__ import annotations

import json
from typing import Any

from aiproviders.contracts import ExecutionContext, StepResult
from aiproviders.definitions.contracts import SkillSpec, thaw_value
from aiproviders.definitions.exceptions import InvalidSkillInputError
from aiproviders.schema import validate_json_schema

MAX_WORKFLOW_CONTEXT_CHARS = 200_000


class SkillWorkflowExecutor:
    def missing_inputs(
        self, skill: SkillSpec, skill_input: dict[str, Any] | None
    ) -> list[str]:
        schema = skill.input_schema
        if schema is None:
            return []
        required = [str(item) for item in schema.get("required") or []]
        payload = skill_input or {}
        return [name for name in required if payload.get(name) in (None, "", [], {})]

    def validate_input(
        self, skill: SkillSpec, skill_input: dict[str, Any] | None
    ) -> dict[str, Any]:
        payload = dict(skill_input or {})
        schema = skill.input_schema
        if schema is None:
            return payload
        try:
            validate_json_schema(payload, thaw_value(schema))
        except Exception as exc:
            raise InvalidSkillInputError(str(exc)) from exc
        return payload

    def run(
        self,
        agent: Any,
        context: ExecutionContext,
        skill: SkillSpec,
        *,
        instruction: str,
        conversation: list[dict[str, Any]] | None,
        skill_input: dict[str, Any],
        forced_tier: str = "",
        forced_model: str = "",
        max_steps: int = 8,
    ) -> tuple[Any, list[dict[str, Any]], str]:
        if len(skill.steps) > max_steps:
            return None, [], "max_steps"
        context.state["skill_input"] = dict(skill_input)
        results: dict[str, Any] = {}
        steps: list[dict[str, Any]] = []
        last_result: Any = None
        for index, step in enumerate(skill.steps, start=1):
            agent._ensure_run_can_continue(context)
            context.skill_step = step
            last_step = index == len(skill.steps)
            context.skill_output_schema = (
                thaw_value(skill.output_schema)
                if last_step and skill.output_schema is not None
                else None
            )
            step_context = _step_context(
                context, skill_input=skill_input, results=results
            )
            _ensure_context_size(step_context)
            raw = agent.provider.execute(
                intent=step.action,
                instruction=_step_instruction(instruction, step),
                conversation=conversation,
                context=step_context,
                output_type=step.output_type,
                tier=forced_tier or step.tier,
                model=forced_model or None,
            )
            if not isinstance(raw, dict):
                context.skill_step = None
                return raw, steps, "failed"
            executed = StepResult(
                result=raw,
                state_changes=dict(raw["state"])
                if isinstance(raw.get("state"), dict)
                else {},
                next=None,
                skill_step_id=step.id,
            )
            last_result = executed.result
            results[step.result_key] = _business_payload(executed.result)
            context.state[step.result_key] = results[step.result_key]
            context.steps.append(executed)
            context.history.append(
                {
                    "intent": step.action,
                    "format": step.output_type,
                    "instruction": instruction,
                    "result": executed.result,
                    "skill_step_id": step.id,
                }
            )
            steps.append(
                {
                    "step": index,
                    "intent": step.action,
                    "format": step.output_type,
                    "result": executed.result,
                    "skill_step_id": step.id,
                }
            )
        context.skill_step = None
        context.skill_output_schema = None
        if skill.output_schema is not None and isinstance(last_result, dict):
            validate_json_schema(
                _business_payload(last_result), thaw_value(skill.output_schema)
            )
        return last_result, steps, "completed"


def _step_instruction(instruction: str, step: Any) -> str:
    extra = " ".join(step.instructions)
    if extra:
        return f"{instruction}\n{extra}"
    return instruction


def _step_context(
    context: ExecutionContext,
    *,
    skill_input: dict[str, Any],
    results: dict[str, Any],
) -> dict[str, Any]:
    payload = dict(context.request.context or {})
    payload["skill_input"] = dict(skill_input)
    payload["skill_results"] = dict(results)
    payload["state"] = dict(context.state)
    return payload


def _ensure_context_size(payload: dict[str, Any]) -> None:
    encoded = json.dumps(payload, ensure_ascii=False, default=str)
    if len(encoded) > MAX_WORKFLOW_CONTEXT_CHARS:
        raise InvalidSkillInputError("Workflow context exceeds the size limit")


def _business_payload(result: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in result.items() if key not in {"usage", "next"}}
