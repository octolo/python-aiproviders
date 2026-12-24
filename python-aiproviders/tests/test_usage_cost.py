from aiproviders.commands.prompt import _format_cost
from aiproviders.providers.openai import OpenAIProvider


def test_cloud_usage_cost_starts_unknown():
    provider = OpenAIProvider()
    assert provider._usage["total_cost"] is None


def test_unknown_cost_is_not_treated_as_zero():
    provider = OpenAIProvider()
    provider._accumulate_usage(
        {"input_tokens": 2, "output_tokens": 1, "total_tokens": 3, "total_cost": None},
        intent="chat",
    )
    assert provider._usage["total_cost"] is None
    assert provider._usage["steps"][0]["cost"] is None
    assert _format_cost(provider._usage["total_cost"]) == "unknown"


def test_local_zero_cost_can_accumulate():
    provider = OpenAIProvider()
    provider._accumulate_usage(
        {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2, "total_cost": 0.0},
        intent="chat",
    )
    assert provider._usage["total_cost"] == 0.0
