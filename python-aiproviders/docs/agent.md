# Agent Architecture

This document describes the current agent loop: policy, planner, executor, router, formats, schemas, and traces.

## Flow

```mermaid
flowchart TB
    INST[instruction] --> FACADE["prompt() / Agent.run()"]
    FACADE --> POLICY[Effective policy]
    POLICY --> SKILL[Optional skill selection]
    SKILL --> PLAN[Planner]
    PLAN --> EXEC[Executor]
    EXEC --> TOOL{registered tool?}
    TOOL -->|yes| RUNTOOL[ToolRegistry]
    TOOL -->|no| ROUTER[Router / provider]
    ROUTER --> LLM[Provider transport]
    EXEC --> STATE[ExecutionContext]
    STATE --> NEXT{next?}
    NEXT -->|yes| PLAN
    NEXT -->|no| OUT[RunResult]
```

## Facade

`AIProviderBase.prompt()` still runs the historical loop and returns `result`, `steps`, `memory`, `usage`, and ordered `traces`. A run that hits `max_steps` returns status `max_steps` with the partial traces instead of raising.

The effective policy is bound before skill selection, planning, tools, compare, or summary. `None` means unconstrained. An empty allowlist denies every candidate. A caller budget can only lower a ceiling.

When `assistant_profile`, `role`, or `skill` is set, the agent resolves definitions, optionally selects one skill, and then either runs the filtered planner loop or a declared workflow. See [DEFINITIONS.md](DEFINITIONS.md).

`aiproviders.helpers.prompt(..., first=True)` keeps one agent loop and retries each LLM call on the next allowed provider after a recoverable error.

Multi-provider routing is opt-in: construct `Agent` with a `Router` and a `RoutingPolicy` that lists `allowed_providers`.

## Planner

`plan()` calls the model with an internal JSON contract. It validates `intent`, `format`, and `confidence`. Confidence below 0.6 falls back to `chat` + `json`. Registered tools appear in the planner intents when the current policy allows them.

## Executor

If the intent is a registered tool, `run_tool()` validates the optional argument schema and refuses a second non-idempotent side-effect call in the same run. `register_tool(..., timeout_seconds=...)` raises `ProviderTimeoutError` when the handler exceeds that limit. Otherwise the executor sends the action to the current provider or router.

## Router

The router applies, in order: allowlist, explicit provider, model availability, and required capabilities from `ModelSpec`. Transient network errors may wait with a short bounded jitter before the next candidate. Programming errors are not retried.

## Context and budgets

Each run owns an `ExecutionContext`: state, steps, traces, usages, deadline, reservations, and policy. `budget={"max_tokens": N}`, `budget={"max_cost": X}`, `budget={"max_output_tokens": N}`, and `budget={"deadline_seconds": S}` stop the next step when the limit is reached. The effective ceiling is the minimum of the defined values. Zero is a real ceiling. Unknown cost blocks a strict monetary budget. The rendered prompt, including role and skill instructions, is estimated before transport.

The output cap sent to the transport is the minimum of the declared output ceiling, the model ceiling, the remaining total tokens after the prompt estimate, and the tokens still affordable under a strict cost budget. If that cap cannot be imposed, a strict run is refused before transport. The guarantee is limited to the prepared request and the known local prices. It is not an absolute invoice ceiling. A late response after the deadline is traced and is not reported as `completed`.

`max_attempts` caps Router attempts for one call. `max_steps=0` returns `max_steps` without a selector or planner call. Compare uses one shared envelope: a failed candidate with unknown usage consumes the remaining strict budget.

## Actions, formats, schemas

Templates live in `providers/actions/`, output instructions in `providers/formats/`, and JSON contracts in `providers/schemas/`. Planner, classify, and `conversation_summary` keep an internal JSON contract. Llama currently supports `text`, plus local JSON for planner and classify.
