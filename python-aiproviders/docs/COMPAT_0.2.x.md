# Compatibility notes for 0.2.x

These notes cover the early stabilization changes. They are semantic corrections, not a new public agent API.

## Structured JSON

A JSON response that is syntactically invalid or does not match the action schema now raises `StructuredParseError` or `InvalidStructuredResponseError`. Previously, invalid JSON could be returned as a successful text payload.

Planner and classify keep an internal JSON contract. A direct `classify` call no longer defaults to `text`.

## Templates and schemas

JSON actions, formats, and schemas are copied deeply at the public boundary. Mutating a returned schema no longer changes the cached resource.

Template interpolation happens in one pass. User text that contains `{{placeholders}}` is preserved.

## Fallback

`prompt(..., first=True)` retries another provider only after a recoverable error (missing token, quota, timeout, structured output failure). Programming and input errors are raised.

`allowed_providers` and `AIPROVIDERS_ALLOWED_PROVIDERS` restrict fallback. A policy refusal never widens the candidate list.

## Models and costs

`model_tiers` holds the `light` / `balanced` / `heavy` mapping. `models` and `get_models()` list discovered models. `get_model_tiers()` still accepts a legacy `models` dict during the transition.

Cloud usage reports `total_cost: None` when the provider does not return a real price. Local Llama usage keeps `0.0` as a documented local policy, not a cloud invoice.

## Django

`GET /aiproviders/prompt/?q=...` no longer runs a paid prompt. Use `POST` with CSRF.

Invalid POST payloads return HTTP 400. Widget context no longer sends the current field value by default.

## Bedrock and Llama

Bedrock API keys are scoped to the provider instance. The process environment is not mutated.

Llama refuses unsupported output formats instead of silently converting them to text. One local engine is serialized per provider instance.
