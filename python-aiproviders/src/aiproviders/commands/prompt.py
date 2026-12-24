"""AI command for running agent tasks."""

from __future__ import annotations

import json
from typing import Any

from clicommands.commands.args import parse_args_from_config
from clicommands.commands.base import Command
from clicommands.utils import format_tabulate, print_header, print_separator
from providerkit.commands.provider import _PROVIDER_COMMAND_CONFIG

from aiproviders.helpers import prompt
from aiproviders.providers import AIProviderBase

_TEXT_KEYS = ("content", "message", "text", "result", "Result")
_ACTIONS = tuple(AIProviderBase.ai_actions)
_FORMATS = ("text", "json", "html", "csv", "xml")


def _format_cost(value: Any) -> str:
    if value is None:
        return "unknown"
    return f"{float(value):.4f}"


def _print_usage_recap(provider) -> None:
    """Print usage recap table (AI calls, input/output tokens, cost)."""
    usage = getattr(provider, "_usage", None) or {}
    steps = usage.get("steps", [])
    if not steps:
        return
    rows = []
    for i, s in enumerate(steps, 1):
        rows.append(
            {
                "Appel": i,
                "Action": s.get("intent", ""),
                "Tokens entrant": s.get("input_tokens", 0),
                "Tokens sortant": s.get("output_tokens", 0),
                "Cost": _format_cost(s.get("cost")),
            }
        )
    rows.append(
        {
            "Appel": "Total",
            "Action": "",
            "Tokens entrant": usage.get("input_tokens", 0),
            "Tokens sortant": usage.get("output_tokens", 0),
            "Cost": _format_cost(usage.get("total_cost")),
        }
    )
    print_separator()
    print_header("AI calls summary")
    print_separator()
    print(format_tabulate(rows, empty_message="Aucun appel."))


_ARG_CONFIG = {
    **_PROVIDER_COMMAND_CONFIG,
    "instruction": {"type": str, "default": ""},
    "query": {"type": str, "default": ""},
    "context": {"type": str, "default": "{}"},
    "conversation": {"type": str, "default": "[]"},
    "intent": {"type": str, "default": ""},
    "output": {"type": str, "default": ""},
    "role": {"type": str, "default": ""},
    "skill": {"type": str, "default": ""},
    "assistant-profile": {"type": str, "default": ""},
    "definitions-dir": {"type": str, "default": ""},
    "skill-input": {"type": str, "default": ""},
    **{name: {"type": "store_true"} for name in (*_ACTIONS, *_FORMATS)},
}


def _answer_text(value: Any) -> str:
    """Return the readable text buried in a provider payload."""
    if value is None:
        return ""
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in "{[":
            try:
                nested = _answer_text(json.loads(text))
            except json.JSONDecodeError:
                return text
            return nested or text
        return text
    if isinstance(value, dict):
        for key in _TEXT_KEYS:
            if key not in value:
                continue
            nested = _answer_text(value[key])
            if nested and nested != value:
                return nested
        return ""
    if isinstance(value, list):
        parts = [_answer_text(item) for item in value]
        return "\n".join(part for part in parts if part)
    return str(value).strip()


def _chosen_name(
    parsed: dict[str, Any], explicit: str, choices: tuple[str, ...]
) -> str:
    flags = [name for name in choices if parsed.get(name)]
    if explicit and flags and explicit not in flags:
        names = ", ".join([explicit, *flags])
        raise ValueError(f"Conflicting choices: {names}")
    if len(flags) > 1:
        raise ValueError(f"Conflicting choices: {', '.join(flags)}")
    return explicit or (flags[0] if flags else "")


def _load_skill_input(path: str | None) -> dict[str, Any] | None:
    if not path:
        return None
    with open(path, encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError("skill_input must be a JSON object")
    return payload


def _business_kwargs(
    parsed: dict[str, Any], skill_input: dict[str, Any] | None
) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    role = str(parsed.get("role") or "").strip()
    skill = str(parsed.get("skill") or "").strip()
    profile = str(
        parsed.get("assistant_profile") or parsed.get("assistant-profile") or ""
    ).strip()
    definitions_dir = str(
        parsed.get("definitions_dir") or parsed.get("definitions-dir") or ""
    ).strip()
    if role:
        payload["role"] = role
    if skill:
        payload["skill"] = skill
    if profile:
        payload["assistant_profile"] = profile
    if definitions_dir:
        payload["definitions_dir"] = definitions_dir
    if skill_input is not None:
        payload["skill_input"] = skill_input
    return payload


def _direct_call(parsed: dict[str, Any]) -> dict[str, str]:
    """Return intent and output format when the planner must be skipped."""
    intent = _chosen_name(parsed, str(parsed.get("intent") or ""), _ACTIONS)
    output = _chosen_name(parsed, str(parsed.get("output") or ""), _FORMATS)
    if intent and intent not in _ACTIONS:
        raise ValueError(f"Unknown intent: {intent}. Choices: {', '.join(_ACTIONS)}")
    if output and output not in _FORMATS:
        raise ValueError(f"Unknown format: {output}. Choices: {', '.join(_FORMATS)}")
    direct: dict[str, str] = {}
    if intent:
        direct["intent"] = intent
        if output:
            direct["output_type"] = output
        elif intent == "classify":
            direct["output_type"] = "json"
        else:
            direct["output_type"] = "text"
    elif output:
        direct["output_type"] = output
    return direct


def _prompt_command(args: list[str]) -> bool:
    parsed = parse_args_from_config(args, _ARG_CONFIG, prog="prompt")
    try:
        direct = _direct_call(parsed)
        context = json.loads(parsed.get("context") or "{}")
        conversation = json.loads(parsed.get("conversation") or "[]")
        skill_input = _load_skill_input(
            parsed.get("skill_input") or parsed.get("skill-input")
        )
    except (json.JSONDecodeError, ValueError, OSError) as exc:
        print(exc)
        return False
    kwargs = {}
    attr = parsed.get("attr")
    kwargs["attribute_search"] = (
        attr.get("kwargs", {}) if isinstance(attr, dict) else {}
    )
    output_format = parsed.get("format", "terminal")
    raw = parsed.get("raw", False)
    instruction = parsed.get("instruction") or parsed.get("query")
    first = parsed.get("first", False)
    business = _business_kwargs(parsed, skill_input)
    pvs_results = prompt(
        instruction,
        first=first,
        conversation=conversation,
        context=context,
        **direct,
        **business,
        **kwargs,
    )
    for pv in pvs_results:
        name = pv["provider"].name
        time = pv["response_time"]
        print_separator()
        print_header(f"{name} - {time}s")
        print_separator()
        provider = pv["provider"]
        payload = pv.get("result")
        if raw:
            if payload is None:
                payload = provider.response(
                    "prompt", raw=raw, output_format=output_format
                )
            print(payload)
        else:
            if payload is None:
                try:
                    payload = provider.get_service_result("prompt")
                except (AttributeError, ValueError):
                    payload = None
            answer = _answer_text(payload)
            print(answer or provider.response("prompt", output_format=output_format))
        _print_usage_recap(provider)
    return True


prompt_command = Command(
    _prompt_command,
    "Run prompt. --chat skips planning. Actions: " + ", ".join(_ACTIONS),
)
