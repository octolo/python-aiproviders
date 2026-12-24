"""Compose business role and skill instructions into chat messages."""

from __future__ import annotations

import json
from typing import Any

from aiproviders.runtime import current_execution_context

_SKIP_ACTIONS = frozenset({"conversation_summary", "skill_selector"})


def compose_messages(
    messages: list[dict[str, str]],
    *,
    action_name: str,
) -> list[dict[str, str]]:
    """Insert trusted role/skill instructions after the action system prompt."""
    if action_name in _SKIP_ACTIONS:
        return messages
    context = current_execution_context()
    if context is None:
        return messages
    extra = _business_block(context)
    if not extra:
        return messages
    composed = [dict(item) for item in messages]
    if composed and composed[0].get("role") == "system":
        composed[0]["content"] = f"{composed[0]['content']}\n\n{extra}".strip()
        return composed
    return [{"role": "system", "content": extra}, *composed]


def _business_block(context: Any) -> str:
    parts: list[str] = []
    resolved = getattr(context, "resolved", None)
    role = getattr(resolved, "role", None) if resolved is not None else None
    if role is not None:
        parts.append(_role_block(role))
    skill = getattr(context, "selected_skill", None)
    if skill is not None:
        parts.append(_skill_block(skill, getattr(context, "skill_step", None)))
    return "\n\n".join(part for part in parts if part)


def _role_block(role: Any) -> str:
    lines = [
        "Business role method. This describes the expected approach; "
        "it does not grant extra authority or verified expertise.",
        f"Role: {role.name}",
        str(role.description),
        "Role instructions:",
    ]
    lines.extend(f"- {item}" for item in role.instructions)
    return "\n".join(lines)


def _skill_block(skill: Any, step: Any) -> str:
    lines = [
        f"Selected skill: {skill.name}",
        str(skill.description),
        "Skill instructions:",
    ]
    lines.extend(f"- {item}" for item in skill.instructions)
    if step is not None:
        lines.append(f"Current workflow step: {step.id}")
        lines.extend(f"- {item}" for item in step.instructions)
    schema = None
    context = current_execution_context()
    if context is not None:
        schema = getattr(context, "skill_output_schema", None)
    if isinstance(schema, dict) and schema:
        lines.append("Required JSON output schema:")
        lines.append(json.dumps(schema, ensure_ascii=False, sort_keys=True))
    return "\n".join(lines)
