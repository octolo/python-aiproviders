"""Versioned list prices used when a provider does not return a real cost."""

from __future__ import annotations

from typing import Any

PRICING_VERSION = "2026-12-01"
PRICING_CURRENCY = "USD"

# USD per million tokens. Values are estimates, not invoices.
_PRICES: dict[str, dict[str, tuple[float, float]]] = {
    "openai": {
        "gpt-4.1": (2.00, 8.00),
        "gpt-4.1-mini": (0.40, 1.60),
    },
    "anthropic": {
        "claude-sonnet-4-5": (3.00, 15.00),
        "claude-3-5-sonnet-latest": (3.00, 15.00),
    },
    "google": {
        "gemini-3.1-flash-lite": (0.10, 0.40),
        "gemini-flash-lite-latest": (0.10, 0.40),
        "gemini-flash-latest": (0.15, 0.60),
        "gemini-2.5-flash": (0.15, 0.60),
        "gemini-2.0-flash": (0.10, 0.40),
    },
    "mistral": {
        "mistral-small-latest": (0.20, 0.60),
        "mistral-large-latest": (2.00, 6.00),
    },
    "scaleway": {
        "llama-3.1-8b-instruct": (0.20, 0.20),
        "mistral-small-3.2-24b-instruct-2506": (0.15, 0.35),
        "qwen3-235b-a22b-instruct-2507": (0.75, 2.25),
    },
    "groq": {
        "llama-3.3-70b-versatile": (0.59, 0.79),
        "openai/gpt-oss-120b": (0.15, 0.75),
    },
    "deepseek": {
        "deepseek-flash": (0.14, 0.28),
        "deepseek-v4-pro": (0.55, 2.19),
        "deepseek-chat": (0.14, 0.28),
        "deepseek-reasoner": (0.55, 2.19),
    },
}


def lookup_price(provider: str, model: str) -> dict[str, Any] | None:
    table = _PRICES.get(str(provider or "").lower())
    if not table:
        return None
    rates = table.get(str(model or ""))
    if rates is None:
        return None
    input_rate, output_rate = rates
    return {
        "version": PRICING_VERSION,
        "currency": PRICING_CURRENCY,
        "input_per_million": input_rate,
        "output_per_million": output_rate,
    }


def estimate_cost(
    provider: str, model: str, usage: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Fill an unknown cloud cost from the versioned table when possible."""
    if not usage:
        return usage
    filled = dict(usage)
    if filled.get("total_cost") is not None:
        filled.setdefault("cost_status", "reported")
        return filled
    price = lookup_price(provider, model)
    if price is None:
        filled["total_cost"] = None
        filled["cost_status"] = "unknown"
        return filled
    inp = int(filled.get("input_tokens") or filled.get("prompt_tokens") or 0)
    out = int(filled.get("output_tokens") or filled.get("completion_tokens") or 0)
    cost = (
        inp * price["input_per_million"] + out * price["output_per_million"]
    ) / 1_000_000
    filled["total_cost"] = round(cost, 8)
    filled["cost_status"] = "estimated"
    filled["pricing_version"] = PRICING_VERSION
    filled["currency"] = PRICING_CURRENCY
    return filled
