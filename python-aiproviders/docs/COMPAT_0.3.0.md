# Compatibility notes for 0.3.0

These notes cover the Lot B agent and router split. The historical `prompt()` facade stays available.

## Facade

`provider.prompt()` and `aiproviders.helpers.prompt()` still return `result`, `steps`, `memory`, and `usage`. The payload now also includes ordered `traces`.

`prompt(..., first=True)` still retries the next allowed provider after a recoverable error. Fallback no longer installs a temporary `_llm_runner` on the provider instance.

## Agent API

The new multi-provider mode is opt-in. Construct `Agent` with a `Router` and a `RoutingPolicy` that lists `allowed_providers`. The default `prompt()` path stays on the current provider.

A route may pin a provider, a tier, or a model. An explicit model on the call is kept. A provider that lacks a required capability is rejected with `UnsupportedCapabilityError`.

## Execution state

Each `prompt()` run owns its usage, memory, state, and traces. Two concurrent runs on the same provider instance do not share those values. The instance fields `_usage` and `_memory` remain a snapshot of the last completed sequential `prompt()` for CLI compatibility.

A step can return `next` to continue and `state` to update the run state. The following step receives `previous_result` and `state` in its context. A repeated `next` instruction stops the run with status `repetition` instead of looping until `max_steps`.

## Tools

`register_tool(name, callable)` still works. A tool may also declare a description, a parameter schema, side effects, and idempotence. A non-idempotent tool with side effects is not retried in the same run.

## Budgets

`budget={"max_tokens": N}` stops the next LLM call once the run has already consumed `N` tokens. `budget={"max_cost": X}` does the same for a known cost. If the accumulated cost is unknown, a monetary budget raises `BudgetExceededError` instead of assuming the limit is respected.
