"""Tool registry with historical callable adapters."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import Any

from aiproviders.exceptions import ProviderTimeoutError
from aiproviders.schema import validate_json_schema


@dataclass
class ToolSpec:
    name: str
    handler: Callable[..., Any]
    description: str = ""
    parameters: dict[str, Any] | None = None
    side_effects: bool = False
    idempotent: bool = True
    timeout_seconds: float | None = None


@dataclass
class ToolRegistry:
    tools: dict[str, ToolSpec] = field(default_factory=dict)

    def register(self, spec: ToolSpec) -> None:
        name = spec.name.strip()
        if not name:
            raise ValueError("Tool name is required")
        self.tools[name] = spec

    def register_callable(
        self,
        name: str,
        handler: Callable[..., Any],
        *,
        description: str = "",
        parameters: dict[str, Any] | None = None,
        side_effects: bool = False,
        idempotent: bool = True,
        timeout_seconds: float | None = None,
    ) -> None:
        self.register(
            ToolSpec(
                name=name,
                handler=handler,
                description=description,
                parameters=parameters,
                side_effects=side_effects,
                idempotent=idempotent,
                timeout_seconds=timeout_seconds,
            )
        )

    def names(self, allowed: set[str] | None = None) -> list[str]:
        names = list(self.tools)
        if allowed is None:
            return names
        return [name for name in names if name in allowed]

    def get(self, name: str) -> ToolSpec:
        if name not in self.tools:
            raise ValueError(f"Unknown tool: {name}")
        return self.tools[name]

    def run(
        self,
        name: str,
        instruction: str,
        *,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        spec = self.get(name)
        payload = dict(arguments or {})
        if spec.parameters:
            validate_json_schema(payload, spec.parameters)
        result = _call_handler(spec, instruction, payload or None)
        return result if isinstance(result, dict) else {"result": result}


def _call_handler(
    spec: ToolSpec, instruction: str, arguments: dict[str, Any] | None
) -> Any:
    def invoke() -> Any:
        if arguments:
            return spec.handler(instruction, **arguments)
        return spec.handler(instruction)

    if spec.timeout_seconds is None:
        return invoke()
    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(invoke)
    try:
        return future.result(timeout=float(spec.timeout_seconds))
    except FutureTimeout as exc:
        future.cancel()
        raise ProviderTimeoutError(f"Tool timed out: {spec.name}") from exc
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
