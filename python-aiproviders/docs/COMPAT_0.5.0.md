# Compatibility notes for 0.5.0

These notes cover conversation summarization.

## Context packing

Conversation turns no longer send the entire stored history when a summary exists. The model receives the latest valid summary plus a recent suffix. Original messages stay in `Message`.

If the packed context still exceeds the usable window after bounded compaction, the API returns HTTP 413 instead of silently dropping messages.

## Summaries

Summaries are versioned snapshots with `covered_from_seq` and `covered_through_seq`. A failed summarizer call does not advance coverage. Hiding a covered message marks the summary `invalid`.

Summary tokens and unknown cost are stored on `ConversationSummary.usage` and on a dedicated Handle trace.

## Commands

`python manage.py summarize_conversations` compacts conversations. No Celery worker is required.

## Routing, models, and operations

`MODEL_LIGHT`, `MODEL_BALANCED`, and `MODEL_HEAVY` are optional config keys. They are accepted by `configure()` and do not affect provider availability.

Capabilities and list prices are declared per provider/model through `get_model_spec()`. Unknown cost stays `None` until a reported or estimated price exists.

Conversation turns default to `first=True`. Comparison is explicit (`compare=true` or `window.AIPROVIDERS_COMPARE_MODE`). History is paginated with `after_seq` and `limit`.

The summarizer uses the same provider allowlist as fallback.

`prompt(..., first=True)` still returns a list of provider results. It no longer writes ProviderKit's private `_service_results_cache["prompt"]`. Callers should read `result` from the returned item. The CLI still falls back to `get_service_result("prompt")` when `result` is absent.

Handle traces keep chronological order in `Handle.response["traces"]` and in `HandleStep` rows.

Package versions are `0.5.0`.
