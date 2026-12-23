from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from functools import lru_cache
from typing import Any

from providerkit.providers.base import ProviderBase

from aiproviders.exceptions import (
    NoTokenError,
    has_usable_llm_response,
    no_token_error_from,
)

_SAFE_JSON_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")


@lru_cache(maxsize=64)
def _load_json(folder: str, name: str) -> dict[str, Any]:
    if not _SAFE_JSON_NAME.match(folder) or not _SAFE_JSON_NAME.match(name):
        raise ValueError(f"Invalid JSON resource name: {folder}/{name}")
    current_dir = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(current_dir, folder, f"{name}.json")
    with open(path, encoding="utf-8") as file:
        return json.load(file)


def _require_choice(value: str, choices: list[str], label: str) -> None:
    known = list(dict.fromkeys(choices))
    if value not in known:
        raise ValueError(f"Unknown {label}: {value}. Choices: {', '.join(known)}")


def _load_schema(name: str) -> dict[str, Any]:
    try:
        return _load_json("schemas", name)
    except FileNotFoundError:
        if name.endswith(".schema"):
            raise
        return _load_json("schemas", f"{name}.schema")


class AIProviderBase(ProviderBase):
    CONFIDENCE_THRESHOLD = 0.6

    _default_services_cfg = {
        "prompt": {
            "label": "Prompt",
            "description": "Prompt",
            "fields": {
                "result": {
                    "label": "Result",
                    "description": "Result",
                    "format": "dict[str, Any]",
                },
            },
        },
        "run_llm_provider": {
            "label": "Run LLM Provider",
            "description": "Run LLM Provider",
            "fields": {
                "result": {
                    "label": "Result",
                    "description": "Result",
                    "format": "dict[str, Any]",
                },
            },
        },
        "get_models": {
            "label": "Get Models",
            "description": "List LLM models",
            "fields": {
                "id": {"label": "ID", "description": "Model ID", "format": "str"},
                "object": {
                    "label": "Object",
                    "description": "Object type",
                    "format": "str",
                },
                "owner": {
                    "label": "Owner",
                    "description": "Model owner",
                    "format": "str",
                },
                "created_at": {
                    "label": "Created At",
                    "description": "Created timestamp",
                    "format": "str",
                },
                "default": {
                    "label": "Default",
                    "description": "Default model marker",
                    "format": "str",
                },
            },
        },
    }
    ai_actions = {
        "extract": {"label": "Extract", "description": "Extract"},
        "generate": {"label": "Generate", "description": "Generate"},
        "summarize": {"label": "Summarize", "description": "Summarize"},
        "translate": {"label": "Translate", "description": "Translate"},
        "classify": {"label": "Classify", "description": "Classify"},
        "analyze": {"label": "Analyze", "description": "Analyze"},
        "detect": {"label": "Detect", "description": "Detect"},
        "verify": {"label": "Verify", "description": "Verify"},
        "validate": {"label": "Validate", "description": "Validate"},
        "enhance": {"label": "Enhance", "description": "Enhance"},
        "optimize": {"label": "Optimize", "description": "Optimize"},
        "chat": {"label": "Chat", "description": "Chat"},
        "action": {"label": "Action", "description": "Action"},
    }
    ai_fields = {
        "instruction": {
            "label": "Instruction",
            "description": "Instruction",
            "format": "str",
        },
        "conversation": {
            "label": "Conversation",
            "description": "Conversation",
            "format": "list[dict[str, Any]]",
        },
        "context": {
            "label": "Context",
            "description": "Context",
            "format": "dict[str, Any]",
        },
        "next": {
            "label": "Next Instruction",
            "description": "Next Instruction",
            "format": "str",
        },
    }

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._memory: dict[str, Any] = {
            "history": [],
            "state": {},
        }
        self._usage: dict[str, Any] = {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "total_cost": 0.0,
            "steps": [],
        }
        self.tools: dict[str, Callable[..., Any]] = {}

    @property
    def models(self) -> list[dict[str, Any]]:
        """Fetch available models from provider."""
        return self.get_models()

    def get_models(self, **kwargs: Any) -> list[dict[str, Any]]:
        """Fetch available models from provider."""
        return []

    def get_action(self, action_name: str) -> dict[str, Any]:
        """Load action template (prompt) from actions/."""
        return _load_json("actions", action_name).copy()

    def get_action_template(
        self, action_name: str, output_type: str = "json"
    ) -> dict[str, str]:
        """Load action + format instruction from formats/. All actions support all formats."""
        action = self.get_action(action_name)
        system = action.get("system", "")
        user = action.get("user", "")
        fmt_config = self.get_output_type(output_type)
        format_instruction = fmt_config.get("instruction", "")
        if format_instruction:
            system = f"{system} {format_instruction}".strip()
        return {"system": system, "user": user}

    def get_output_type(self, output_type: str) -> dict[str, Any]:
        """Load response type config (json, xml, csv, html, text) from formats/."""
        return _load_json("formats", output_type)

    def get_schema(self, schema_name: str) -> dict[str, Any]:
        return _load_schema(schema_name).copy()

    def get_combined_schema(self, action: str, output_type: str) -> dict[str, Any]:
        """Load schema for action+format. Falls back to action schema for json."""
        combined = f"{action}.{output_type}"
        try:
            return _load_json("schemas", combined).copy()
        except FileNotFoundError:
            pass
        if output_type == "json":
            return _load_schema(f"{action}.schema").copy()
        return _load_schema("base_action.schema").copy()

    @property
    def available_intents(self) -> list[str]:
        return list(self.ai_actions.keys())

    @property
    def available_formats(self) -> list[str]:
        """Formats from formats/ folder: json, xml, csv, html, text."""
        return ["json", "xml", "csv", "html", "text"]

    def get_formats_descriptions(self) -> str:
        """Format names with descriptions to help planner choose (e.g. richtext context → html)."""
        parts = []
        for name in self.available_formats:
            cfg = self.get_output_type(name)
            desc = cfg.get("description", name)
            parts.append(f"{name}: {desc}")
        return "; ".join(parts)

    def _accumulate_usage(self, usage: dict[str, Any], intent: str = "request") -> None:
        """Add usage to totals and append step."""
        if not usage:
            return
        inp = usage.get("input_tokens") or usage.get("prompt_tokens", 0)
        out = usage.get("output_tokens") or usage.get("completion_tokens", 0)
        total = usage.get("total_tokens") or (inp + out)
        cost = float(usage.get("total_cost", 0.0))
        self._usage["input_tokens"] += inp
        self._usage["output_tokens"] += out
        self._usage["total_tokens"] += total
        self._usage["total_cost"] += cost
        self._usage["steps"].append(
            {
                "intent": intent,
                "input_tokens": inp,
                "output_tokens": out,
                "total_tokens": total,
                "cost": cost,
            }
        )

    def run_llm_provider(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Dispatch to provider impl and accumulate usage from each response."""
        intent = payload.get("type", "request")
        payload_copy = {**payload}
        try:
            response = self._run_llm_provider_impl(payload_copy)
        except NoTokenError:
            raise
        except Exception as exc:
            wrapped = no_token_error_from(
                exc, provider=str(getattr(self, "name", "") or "")
            )
            if wrapped is not None:
                raise wrapped from exc
            raise
        if not has_usable_llm_response(response):
            raise NoTokenError(
                f"Provider {getattr(self, 'name', '')} returned no tokens"
            )
        usage = response.get("usage", {}) if isinstance(response, dict) else {}
        self._accumulate_usage(usage, intent=intent)
        return response

    def _call_llm(self, payload: dict[str, Any]) -> dict[str, Any]:
        runner = getattr(self, "_llm_runner", None)
        if callable(runner):
            return runner(payload)
        return self.run_llm_provider(payload)

    def _run_llm_provider_impl(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Provider-specific LLM call. Override in subclasses (e.g. Scaleway)."""
        raise NotImplementedError

    def plan(
        self,
        instruction: str,
        conversation: list[dict[str, Any]] | None = None,
        context: dict[str, Any] | None = None,
        tier: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Plan intent + format based on instruction, context and conversation. Falls back to chat+json if confidence low."""
        payload = {
            "type": "planner",
            "instruction": instruction,
            "conversation": conversation,
            "context": context,
            "intents": self.available_intents,
            "formats": self.available_formats,
            "formats_descriptions": self.get_formats_descriptions(),
        }
        if tier:
            payload["tier"] = tier
        result = self._call_llm(payload)
        intent = result.get("intent", "generate")
        output_type = result.get("format", "json")
        confidence = result.get("confidence", 1.0)
        if confidence < self.CONFIDENCE_THRESHOLD:
            return {"intent": "chat", "format": "json", "confidence": confidence}
        return {
            "intent": intent,
            "format": output_type,
            "confidence": confidence,
            **result,
        }

    def execute(
        self,
        intent: str,
        instruction: str,
        conversation: list[dict[str, Any]] | None = None,
        context: dict[str, Any] | None = None,
        output_type: str | None = None,
        tier: str | None = None,
    ) -> dict[str, Any]:
        """Execute intent with output_type. Uses run_llm_provider() → provider+model."""
        output_type = output_type or "json"
        if intent in self.tools:
            return self.run_tool(intent, instruction)
        payload = {
            "type": intent,
            "instruction": instruction,
            "conversation": conversation,
            "context": context,
            "output_type": output_type,
        }
        if tier:
            payload["tier"] = tier
        result = self._call_llm(payload)
        return result if isinstance(result, dict) else {"result": result}

    def register_tool(self, name: str, func: Callable[..., Any]) -> None:
        self.tools[name] = func

    def run_tool(self, name: str, instruction: str) -> dict[str, Any]:
        if name not in self.tools:
            raise ValueError(f"Unknown tool: {name}")
        result = self.tools[name](instruction)
        return result if isinstance(result, dict) else {"result": result}

    def prompt(
        self,
        instruction: str | None = None,
        conversation: list[dict[str, Any]] | None = None,
        context: dict[str, Any] | None = None,
        max_steps: int = 8,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Agent loop: plan -> execute -> memory -> next or stop."""
        instruction = instruction or kwargs.get("instruction", "")
        forced_intent = str(kwargs.get("intent") or "").strip()
        forced_format = str(kwargs.get("output_type") or "").strip()
        forced_tier = str(kwargs.get("tier") or "").strip()
        if forced_intent:
            _require_choice(
                forced_intent,
                [*self.available_intents, *self.tools],
                "intent",
            )
        if forced_format:
            _require_choice(forced_format, self.available_formats, "format")
        if forced_tier:
            _require_choice(forced_tier, ["light", "balanced", "heavy"], "tier")
        steps: list[dict[str, Any]] = []
        current_instruction = instruction
        self._memory = {"history": [], "state": {}}
        self._usage = {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "total_cost": 0.0,
            "steps": [],
        }

        for step in range(max_steps):
            if forced_intent:
                intent = forced_intent
                output_type = forced_format or "text"
            else:
                plan = self.plan(
                    current_instruction,
                    conversation=conversation,
                    context=context,
                    tier=forced_tier or None,
                )
                intent = plan.get("intent", "generate")
                output_type = forced_format or plan.get("format", "json")

            result = self.execute(
                intent=intent,
                instruction=current_instruction,
                conversation=conversation,
                context=context,
                output_type=output_type,
                tier=forced_tier or None,
            )

            self._memory["history"].append(
                {
                    "intent": intent,
                    "format": output_type,
                    "instruction": current_instruction,
                    "result": result,
                }
            )

            steps.append(
                {
                    "step": step + 1,
                    "intent": intent,
                    "format": output_type,
                    "result": result,
                }
            )

            next_instruction = result.get("next") if isinstance(result, dict) else None
            if not next_instruction:
                return {
                    "result": result,
                    "steps": steps,
                    "memory": self._memory,
                    "usage": self._usage,
                }

            current_instruction = next_instruction

        raise RuntimeError("Max steps reached")
