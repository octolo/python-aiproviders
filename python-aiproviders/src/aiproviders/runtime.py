"""Per-run bindings. Provider instances stay free of call-scoped state."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from aiproviders.contracts import ExecutionContext
from aiproviders.exceptions import ProviderTimeoutError

_ACTIVE_CONTEXT: ContextVar[ExecutionContext | None] = ContextVar(
    "aiproviders_execution_context", default=None
)
_ACTIVE_RUNNER: ContextVar[Callable[[dict[str, Any]], dict[str, Any]] | None] = (
    ContextVar("aiproviders_llm_runner", default=None)
)


def current_execution_context() -> ExecutionContext | None:
    return _ACTIVE_CONTEXT.get()


def current_llm_runner() -> Callable[[dict[str, Any]], dict[str, Any]] | None:
    return _ACTIVE_RUNNER.get()


def remaining_timeout(default: float) -> float:
    """Return a transport timeout bounded by the active run deadline."""
    context = current_execution_context()
    if context is None or context.deadline is None:
        return default
    remaining = context.deadline - time.monotonic()
    if remaining <= 0:
        raise ProviderTimeoutError("Run deadline exceeded")
    return min(float(default), remaining)


@contextmanager
def bind_execution_context(context: ExecutionContext) -> Iterator[ExecutionContext]:
    token = _ACTIVE_CONTEXT.set(context)
    try:
        yield context
    finally:
        _ACTIVE_CONTEXT.reset(token)


@contextmanager
def bind_llm_runner(
    runner: Callable[[dict[str, Any]], dict[str, Any]] | None,
) -> Iterator[None]:
    token = _ACTIVE_RUNNER.set(runner)
    try:
        yield
    finally:
        _ACTIVE_RUNNER.reset(token)
