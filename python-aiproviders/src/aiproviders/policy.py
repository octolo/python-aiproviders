"""Effective policy intersection. None means unconstrained; empty means deny."""

from __future__ import annotations

import math
import os
from decimal import ROUND_FLOOR, Decimal
from typing import Any

_ALLOWED_ENV = "AIPROVIDERS_ALLOWED_PROVIDERS"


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


def env_allowed_providers() -> set[str] | None:
    """Return the environment allowlist. ``None`` is unset; empty denies all."""
    raw = os.getenv(_ALLOWED_ENV)
    if raw is None:
        return None
    return {part.strip() for part in raw.split(",") if part.strip()}


def provider_supports_output_limit(provider: Any) -> bool:
    """Return whether the adapter can impose a transport output ceiling."""
    flag = getattr(provider, "supports_output_limit", True)
    if callable(flag):
        return bool(flag())
    return bool(flag)


def affordable_output_tokens(
    remaining_cost: float,
    input_tokens: int,
    price: dict[str, Any] | None,
) -> int | None:
    """Return the output tokens that still fit in *remaining_cost*.

    ``None`` means the output price does not constrain the request. Zero means
    the remaining budget cannot fund a useful completion.
    """
    if not price:
        return None
    currency = str(price.get("currency") or "USD")
    if currency != "USD":
        raise ValueError("Unsupported pricing currency")
    input_rate = Decimal(str(price.get("input_per_million") or 0))
    output_rate = Decimal(str(price.get("output_per_million") or 0))
    remaining = Decimal(str(remaining_cost))
    input_cost = (Decimal(int(input_tokens)) * input_rate) / Decimal(1_000_000)
    leftover = remaining - input_cost
    if leftover < 0:
        return 0
    if output_rate == 0:
        return None
    tokens = (leftover * Decimal(1_000_000) / output_rate).to_integral_value(
        rounding=ROUND_FLOOR
    )
    return max(0, int(tokens))


def copy_allowlist(value: Any) -> set[str] | None:
    if value is None:
        return None
    return {str(item) for item in value}
