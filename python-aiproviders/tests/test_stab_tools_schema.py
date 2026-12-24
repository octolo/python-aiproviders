import time

import pytest
from aiproviders.exceptions import InvalidStructuredResponseError, ProviderTimeoutError
from aiproviders.providers.llama import LlamaProvider
from aiproviders.schema import validate_json_schema
from aiproviders.tools import ToolRegistry, ToolSpec


def test_tool_validates_omitted_arguments_against_required_schema():
    registry = ToolRegistry()
    called = {"count": 0}

    def handler(instruction, query=None):
        called["count"] += 1
        return {"result": query}

    registry.register(
        ToolSpec(
            name="lookup",
            handler=handler,
            parameters={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        )
    )
    with pytest.raises(InvalidStructuredResponseError):
        registry.run("lookup", "find")
    assert called["count"] == 0


def test_tool_timeout_returns_without_waiting_for_the_worker():
    registry = ToolRegistry()

    def slow(instruction):
        time.sleep(0.4)
        return {"result": instruction}

    registry.register(ToolSpec(name="slow", handler=slow, timeout_seconds=0.05))
    started = time.monotonic()
    with pytest.raises(ProviderTimeoutError, match="timed out"):
        registry.run("slow", "wait")
    assert time.monotonic() - started < 0.25


def test_schema_enforces_max_length_and_rejects_unknown_keywords():
    with pytest.raises(InvalidStructuredResponseError, match="maxLength"):
        validate_json_schema("abcd", {"type": "string", "maxLength": 2})
    with pytest.raises(InvalidStructuredResponseError, match="unsupported"):
        validate_json_schema("ok", {"type": "string", "unsupportedKeyword": True})


def test_schema_rejects_non_finite_numbers():
    with pytest.raises(InvalidStructuredResponseError, match="finite"):
        validate_json_schema(float("nan"), {"type": "number"})
    with pytest.raises(InvalidStructuredResponseError, match="finite"):
        validate_json_schema(float("inf"), {"type": "number", "minimum": 0})


def test_llama_does_not_advertise_generic_structured_json():
    provider = LlamaProvider()
    assert "structured_json" not in provider.capabilities()
    spec = provider.get_model_spec(provider.default_model)
    assert "structured_json" not in spec.capabilities
