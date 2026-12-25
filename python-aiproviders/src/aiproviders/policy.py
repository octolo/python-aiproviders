"""Effective policy intersection. None means unconstrained; empty means deny."""

from __future__ import annotations

import math
from typing import Any


def strictest_limit(*values: Any) -> Any:
    """Return the minimum defined numeric limit. Zero stays a real ceiling."""
    defined = [item for item in values if item is not None]
    return min(defined) if defined else None


def intersect_allowlists(*values: Any) -> set[str] | None:
    """Intersect allowlists. ``None`` is unconstrained; ``[]`` denies all."""
    current: set[str] | None = None
    for value in values:
        if value is None:
            continue
        names = {str(item) for item in value}
        current = names if current is None else current & names
    return current


def parse_limit(
    value: Any,
    *,
    integer: bool = False,
    label: str = "limit",
) -> int | float | None:
    """Validate a caller or policy numeric ceiling."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Invalid {label}")
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"Invalid {label}")
    if integer:
        if number != int(number):
            raise ValueError(f"Invalid {label}")
        return int(number)
    return number


def required_capabilities(payload: dict[str, Any]) -> frozenset[str]:
    """Capabilities required by the action and output format of one call."""
    needed = {"chat"}
    intent = str(payload.get("type") or "")
    output_type = str(payload.get("output_type") or "")
    json_intents = {
        "planner",
        "skill_selector",
        "classify",
        "conversation_summary",
    }
    if intent in json_intents or output_type == "json" or payload.get("schema"):
        needed.add("structured_json")
    return frozenset(needed)
