"""Regression tests for audited CORE-01 to CORE-06 and CORE-11."""

from __future__ import annotations

import threading
import time

import pytest
from aiproviders.commands.prompt import _direct_call
from aiproviders.exceptions import (
    InvalidStructuredResponseError,
    StructuredParseError,
)
from aiproviders.providers.openai import OpenAIProvider
from aiproviders.providers.scaleway import ScalewayProvider


def _provider() -> OpenAIProvider:
    provider = OpenAIProvider()
    provider._models_cache = [{"id": "gpt-4.1"}, {"id": "gpt-4.1-mini"}]
    return provider


def test_core01_schema_copy_is_isolated_between_instances():
    first = OpenAIProvider()
    schema = first.get_schema("classify")
    schema["properties"]["classify"]["enum"] = ["mutated"]

    second = ScalewayProvider()
    restored = second.get_schema("classify")
    cached = first.get_schema("classify.schema")

    assert restored["properties"]["classify"]["enum"] == []
    assert cached["properties"]["classify"]["enum"] == []
    assert restored is not schema
    assert restored["properties"] is not schema["properties"]


def test_core01_planner_enum_mutation_does_not_leak(monkeypatch):
    provider = _provider()

    def fake_complete(messages, **kwargs):
        return '{"intent": "chat", "format": "text", "confidence": 0.9}', None

    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    provider._planner(instruction="bonjour", intents=["chat"], formats=["text"])

    other = ScalewayProvider()
    schema = other.get_schema("planner")
    assert "enum" not in schema["properties"]["intent"]
    assert "enum" not in schema["properties"]["format"]


def test_core01_format_and_action_copies_are_isolated():
    provider = OpenAIProvider()
    fmt = provider.get_output_type("json")
    action = provider.get_action("classify")
    fmt["instruction"] = "MUTATED"
    action["system"] = "MUTATED"

    other = ScalewayProvider()
    assert other.get_output_type("json")["instruction"] != "MUTATED"
    assert other.get_action("classify")["system"] != "MUTATED"


def test_core02_invalid_json_is_a_parse_error(monkeypatch):
    provider = _provider()

    def fake_complete(messages, **kwargs):
        return "{not json", None

    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    with pytest.raises(StructuredParseError):
        provider._chat_completion(
            "generate",
            instruction="write a note",
            output_type="json",
        )


def test_core02_valid_json_must_match_schema(monkeypatch):
    provider = _provider()

    def fake_complete(messages, **kwargs):
        return '{"foo": 1}', None

    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    with pytest.raises(InvalidStructuredResponseError):
        provider._chat_completion(
            "generate",
            instruction="write a note",
            output_type="json",
        )


def test_core02_non_object_json_is_rejected(monkeypatch):
    provider = _provider()

    def fake_complete(messages, **kwargs):
        return '["a"]', None

    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    with pytest.raises(InvalidStructuredResponseError):
        provider._chat_completion(
            "generate",
            instruction="write a note",
            output_type="json",
        )


def test_core02_conforming_json_is_accepted(monkeypatch):
    provider = _provider()

    def fake_complete(messages, **kwargs):
        return (
            '{"type": "note", "title": "Hello", "content": "World"}',
            {"input_tokens": 2, "output_tokens": 3, "total_tokens": 5},
        )

    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    result = provider._chat_completion(
        "generate",
        instruction="write a note",
        output_type="json",
    )
    assert result["title"] == "Hello"
    assert result["usage"]["total_tokens"] == 5


def test_core03_forced_classify_keeps_structured_label(monkeypatch):
    provider = _provider()
    seen: dict[str, object] = {}

    def fake_complete(messages, **kwargs):
        seen["schema"] = kwargs.get("json_schema")
        return '{"classify": "chat", "confidence": 0.91}', None

    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    result = provider.prompt("hello", intent="classify")

    assert seen["schema"] is not None
    assert result["result"]["classify"] == "chat"
    assert result["steps"][0]["intent"] == "classify"


def test_core03_cli_classify_does_not_force_text():
    direct = _direct_call({"classify": True, "intent": "", "output": "", "chat": False})
    assert direct["intent"] == "classify"
    assert direct.get("output_type") in {None, "", "json"}


def test_core03_cli_chat_can_keep_text_presentation():
    direct = _direct_call({"chat": True, "intent": "", "output": ""})
    assert direct["intent"] == "chat"
    assert direct["output_type"] == "text"


def test_core04_unknown_intent_is_rejected(monkeypatch):
    provider = _provider()

    monkeypatch.setattr(
        provider,
        "_call_llm",
        lambda payload: {
            "intent": "not_an_action",
            "format": "json",
            "confidence": 0.95,
        },
    )
    with pytest.raises(ValueError, match="intent"):
        provider.plan("do something")


def test_core04_unknown_format_is_rejected(monkeypatch):
    provider = _provider()

    monkeypatch.setattr(
        provider,
        "_call_llm",
        lambda payload: {
            "intent": "chat",
            "format": "not_a_format",
            "confidence": 0.95,
        },
    )
    with pytest.raises(ValueError, match="format"):
        provider.plan("do something")


def test_core04_malformed_plan_is_not_full_confidence(monkeypatch):
    provider = _provider()

    monkeypatch.setattr(
        provider,
        "_call_llm",
        lambda payload: {"intent": "chat", "format": "json"},
    )
    with pytest.raises((TypeError, ValueError)):
        provider.plan("do something")


def test_core04_non_numeric_confidence_is_rejected(monkeypatch):
    provider = _provider()

    monkeypatch.setattr(
        provider,
        "_call_llm",
        lambda payload: {
            "intent": "chat",
            "format": "json",
            "confidence": "high",
        },
    )
    with pytest.raises((TypeError, ValueError)):
        provider.plan("do something")


def test_core04_confidence_outside_unit_interval_is_rejected(monkeypatch):
    provider = _provider()

    monkeypatch.setattr(
        provider,
        "_call_llm",
        lambda payload: {
            "intent": "chat",
            "format": "json",
            "confidence": 1.5,
        },
    )
    with pytest.raises(ValueError, match="confidence"):
        provider.plan("do something")


def test_core04_low_valid_confidence_falls_back_to_chat(monkeypatch):
    provider = _provider()

    monkeypatch.setattr(
        provider,
        "_call_llm",
        lambda payload: {
            "intent": "extract",
            "format": "json",
            "confidence": 0.2,
        },
    )
    plan = provider.plan("do something")
    assert plan["intent"] == "chat"
    assert plan["format"] in provider.available_formats
    assert plan["confidence"] == 0.2


def test_core05_default_labels_are_rendered_in_the_prompt(monkeypatch):
    provider = _provider()
    seen: dict[str, object] = {}

    def fake_complete(messages, **kwargs):
        seen["messages"] = messages
        return '{"classify": "chat", "confidence": 0.8}', None

    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    result = provider._classify(instruction="invoice")

    user = seen["messages"][1]["content"]
    assert result["classify"] == "chat"
    assert "Labels:" in user
    for label in provider.available_intents:
        assert label in user


def test_core05_custom_labels_are_rendered(monkeypatch):
    provider = _provider()
    seen: dict[str, object] = {}

    def fake_complete(messages, **kwargs):
        seen["messages"] = messages
        return '{"classify": "billing", "confidence": 0.8}', None

    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    result = provider._classify(
        instruction="invoice",
        labels=["billing", "support"],
    )

    user = seen["messages"][1]["content"]
    assert result["classify"] == "billing"
    assert "billing" in user
    assert "support" in user


def test_core05_empty_or_duplicate_labels_are_rejected():
    provider = _provider()
    with pytest.raises(ValueError, match="label"):
        provider._classify(instruction="invoice", labels=[])
    with pytest.raises(ValueError, match="label"):
        provider._classify(instruction="invoice", labels=["billing", "billing"])
    with pytest.raises(ValueError, match="label"):
        provider._classify(instruction="invoice", labels=["billing", "  "])


def test_core06_user_placeholders_are_preserved():
    provider = OpenAIProvider()
    messages = provider._render_messages(
        {"user": "Instruction: {{instruction}}"},
        {"instruction": "Use the template {{customer}} please\nkeep blank lines\n"},
    )
    assert messages == [
        {
            "role": "user",
            "content": (
                "Instruction: Use the template {{customer}} please\nkeep blank lines\n"
            ),
        }
    ]


def test_core06_injected_values_are_not_treated_as_templates():
    provider = OpenAIProvider()
    messages = provider._render_messages(
        {
            "user": (
                "Instruction: {{instruction}}\n"
                "Context: {{context}}\n"
                "Conversation: {{conversation}}"
            )
        },
        {
            "instruction": "hello {{context}}",
            "context": {"note": "keep {{instruction}}"},
        },
    )
    content = messages[0]["content"]
    assert "hello {{context}}" in content
    assert "keep {{instruction}}" in content
    assert "Conversation:" not in content


def test_core06_missing_variables_are_removed_from_the_template_only():
    provider = OpenAIProvider()
    messages = provider._render_messages(
        {"user": "Instruction: {{instruction}}\nContext: {{context}}"},
        {"instruction": "plain text"},
    )
    assert messages[0]["content"] == "Instruction: plain text"


def test_core11_concurrent_calls_keep_independent_tiers(monkeypatch):
    provider = _provider()
    observed: dict[str, str] = {}
    barrier = threading.Barrier(2)

    def fake_complete(messages, **kwargs):
        observed[threading.current_thread().name] = provider.active_model
        barrier.wait(timeout=2)
        time.sleep(0.05)
        observed[f"{threading.current_thread().name}-after"] = provider.active_model
        return '{"result": "ok"}', {
            "input_tokens": 1,
            "output_tokens": 1,
            "total_tokens": 2,
        }

    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    errors: list[BaseException] = []

    def run(tier: str) -> None:
        try:
            provider.run_llm_provider(
                {
                    "type": "chat",
                    "instruction": "hi",
                    "output_type": "text",
                    "tier": tier,
                }
            )
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    light = threading.Thread(target=run, args=("light",), name="light")
    heavy = threading.Thread(target=run, args=("heavy",), name="heavy")
    light.start()
    heavy.start()
    light.join()
    heavy.join()

    assert errors == []
    assert observed["light"] == "gpt-4.1-mini"
    assert observed["heavy"] == "gpt-4.1"
    assert observed["light-after"] == "gpt-4.1-mini"
    assert observed["heavy-after"] == "gpt-4.1"
