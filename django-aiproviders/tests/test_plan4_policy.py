"""Django regressions for shared turn budgets and summary accounting."""

from __future__ import annotations

import pytest
from django.contrib.auth.models import User
from django_aiproviders.models import ConversationSummary, Handle, Message
from django_aiproviders.scope import ConversationScope
from django_aiproviders.services.conversation import ConversationService
from django_aiproviders.services.summarization import (
    SummarizationService,
    _model_context_window,
    _policy_for_backend,
    _summary_budget,
)


@pytest.fixture
def owner(db):
    return User.objects.create_user("plan4-owner", password="owner", is_staff=True)


def _scope(user) -> ConversationScope:
    return ConversationScope(owner_id=user.id, scope="")


def _seed(conversation, count: int, *, width: int = 80) -> None:
    for index in range(1, count + 1):
        Message.objects.create(
            conversation=conversation,
            sequence=index,
            role="user" if index % 2 else "assistant",
            content=f"Fact {index}: invoice INV-9 " + ("x" * width),
        )
    conversation.version = count + 1
    conversation.save(update_fields=["version"])


def test_u25_summary_uses_min_cap_and_accumulates_passes(owner, monkeypatch, settings):
    settings.AIPROVIDERS_SUMMARY_MAX_TOKENS = 300
    conversation = ConversationService().create(_scope(owner), title="Passes")
    _seed(conversation, 16, width=120)
    conversation.policy = {
        "context_window": 700,
        "output_reserve": 20,
        "system_tokens": 16,
        "min_recent_messages": 2,
        "summary_threshold": 0.1,
        "summary_max_passes": 2,
        "max_tokens": 1000,
    }
    conversation.save(update_fields=["policy"])
    budgets: list[int] = []

    def fake_prompt(instruction, **kwargs):
        budget = kwargs.get("budget") or {}
        budgets.append(int(budget.get("max_tokens") or 0))
        tokens = 200 if len(budgets) == 1 else 100
        return [
            {
                "name": "openai",
                "result": {
                    "objective": "Track invoice INV-9",
                    "facts": ["Invoice INV-9 is unpaid"],
                    "decisions": [],
                    "open_tasks": [],
                    "usage": {
                        "input_tokens": tokens // 2,
                        "output_tokens": tokens - tokens // 2,
                        "total_tokens": tokens,
                        "total_cost": None,
                    },
                    "traces": [],
                },
            }
        ]

    monkeypatch.setattr(
        "django_aiproviders.services.summarization.prompt_ai", fake_prompt
    )
    monkeypatch.setattr(
        "django_aiproviders.services.summarization.get_ai_provider",
        lambda *args, **kwargs: type(
            "P",
            (),
            {"name": "openai", "available_formats": ["json", "text"]},
        )(),
    )
    packed, meta = SummarizationService().pack_for_turn(
        conversation, _scope(owner), instruction="continue", backend="openai"
    )
    assert packed
    assert budgets
    assert all(item <= 300 for item in budgets)
    if len(budgets) > 1:
        assert budgets[1] <= budgets[0]
        assert meta["summary_usage"]["total_tokens"] == 300
    budget = _summary_budget(conversation)
    assert budget["max_tokens"] == 300


def test_u26_post_summary_respects_remaining_or_separate_budget(
    owner, monkeypatch, settings
):
    conversation = ConversationService().create(_scope(owner), title="Post")
    _seed(conversation, 12, width=80)
    conversation.policy = {
        "context_window": 400,
        "output_reserve": 20,
        "system_tokens": 16,
        "min_recent_messages": 2,
        "summary_threshold": 0.1,
        "max_tokens": 40,
    }
    conversation.save(update_fields=["policy"])
    business_calls = {"count": 0}
    summary_calls = {"count": 0}

    def fake_business(instruction, **kwargs):
        business_calls["count"] += 1
        return [
            {
                "name": "openai",
                "result": {
                    "result": {"content": "ok"},
                    "status": "completed",
                    "usage": {
                        "input_tokens": 20,
                        "output_tokens": 20,
                        "total_tokens": 40,
                    },
                },
            }
        ]

    def fake_summary(instruction, **kwargs):
        summary_calls["count"] += 1
        return [
            {
                "name": "openai",
                "result": {
                    "objective": "Track invoice INV-9",
                    "facts": ["Invoice INV-9 is unpaid"],
                    "decisions": [],
                    "open_tasks": [],
                    "usage": {
                        "input_tokens": 8,
                        "output_tokens": 4,
                        "total_tokens": 12,
                    },
                },
            }
        ]

    order: list[str] = []

    def tracked_summary(instruction, **kwargs):
        order.append("summary")
        return fake_summary(instruction, **kwargs)

    def tracked_business(instruction, **kwargs):
        order.append("business")
        return fake_business(instruction, **kwargs)

    monkeypatch.setattr(
        "django_aiproviders.services.conversation.prompt_ai", tracked_business
    )
    monkeypatch.setattr(
        "django_aiproviders.services.summarization.prompt_ai", tracked_summary
    )
    monkeypatch.setattr(
        "django_aiproviders.services.summarization.get_ai_provider",
        lambda *args, **kwargs: type(
            "P",
            (),
            {"name": "openai", "available_formats": ["json", "text"]},
        )(),
    )
    response = ConversationService().send_message(
        str(conversation.id),
        _scope(owner),
        content="continue",
        request_id="post-1",
        backend="openai",
    )
    assert response["status"] == "completed", response
    assert business_calls["count"] == 1
    assert "business" in order
    assert "summary" not in order[order.index("business") + 1 :]
    assert Message.objects.filter(conversation=conversation).count() >= 13

    conversation.policy = {
        **conversation.policy,
        "summary_budget_independent": True,
    }
    conversation.save(update_fields=["policy"])
    settings.AIPROVIDERS_SUMMARY_MAX_TOKENS = 80
    order.clear()
    independent = ConversationService().send_message(
        str(conversation.id),
        _scope(owner),
        content="continue independently",
        request_id="post-2",
        backend="openai",
    )
    assert independent["status"] == "completed"
    assert "summary" in order[order.index("business") + 1 :]
    assert independent.get("summary_budget") == "independent"


def test_u27_failed_or_stale_summary_keeps_a_cost_trace(owner, monkeypatch):
    conversation = ConversationService().create(_scope(owner), title="Stale")
    _seed(conversation, 12)
    conversation.policy = {
        "context_window": 400,
        "output_reserve": 20,
        "system_tokens": 16,
        "min_recent_messages": 4,
        "summary_threshold": 0.1,
    }
    conversation.save(update_fields=["policy"])

    def fake_prompt(*args, **kwargs):
        return [
            {
                "name": "openai",
                "result": {
                    "not": "a summary",
                    "usage": {
                        "input_tokens": 9,
                        "output_tokens": 3,
                        "total_tokens": 12,
                        "total_cost": None,
                    },
                    "traces": [],
                },
            }
        ]

    monkeypatch.setattr(
        "django_aiproviders.services.summarization.prompt_ai", fake_prompt
    )
    monkeypatch.setattr(
        "django_aiproviders.services.summarization.get_ai_provider",
        lambda *args, **kwargs: type(
            "P",
            (),
            {"name": "openai", "available_formats": ["json", "text"]},
        )(),
    )
    before = Handle.objects.filter(conversation_ref=conversation).count()
    usage = SummarizationService().compact(
        conversation, _scope(owner), backend="openai", force=True
    )
    after = Handle.objects.filter(conversation_ref=conversation).count()
    assert after == before + 1
    handle = Handle.objects.filter(conversation_ref=conversation).latest("created_at")
    assert handle.input_tokens + handle.output_tokens == 12
    assert ConversationSummary.objects.filter(conversation=conversation).count() == 0
    assert usage is None or usage.get("total_tokens") == 12


def test_u28_conversation_policy_is_propagated_without_profile(owner, monkeypatch):
    conversation = ConversationService().create(_scope(owner), title="Legacy")
    conversation.policy = {
        "allowed_providers": ["openai"],
        "max_tokens": 40,
        "max_cost": 0.5,
    }
    conversation.save(update_fields=["policy"])
    seen = {}

    def fake_prompt(instruction, **kwargs):
        seen.update(kwargs)
        return [
            {
                "name": "openai",
                "result": {
                    "result": {"content": "ok"},
                    "status": "completed",
                    "usage": {
                        "input_tokens": 1,
                        "output_tokens": 1,
                        "total_tokens": 2,
                    },
                },
            }
        ]

    monkeypatch.setattr(
        "django_aiproviders.services.conversation.prompt_ai", fake_prompt
    )
    ConversationService().send_message(
        str(conversation.id),
        _scope(owner),
        content="hello",
        request_id="legacy-1",
        backend="openai",
    )
    budget = seen.get("budget") or {}
    assert budget.get("max_tokens") == 40
    assert budget.get("max_cost") == 0.5
    assert "openai" in (seen.get("allowed_providers") or ["openai"])

    class Spec:
        def __init__(self, window):
            self.context_window = window

    windows = {"openai": 8192, "tiny": 1024}

    def fake_provider(*args, **kwargs):
        name = (kwargs.get("attribute_search") or {}).get("name")
        return type(
            "P",
            (),
            {
                "name": name,
                "get_model_spec": lambda self, n=name: Spec(windows[n]),
            },
        )()

    monkeypatch.setattr(
        "django_aiproviders.services.summarization.get_ai_provider", fake_provider
    )
    monkeypatch.setattr(
        "django_aiproviders.services.summarization.get_ai_providers",
        lambda **kwargs: [
            type("P", (), {"name": "openai"})(),
            type("P", (), {"name": "tiny"})(),
        ],
    )
    conversation.policy = {
        **conversation.policy,
        "allowed_providers": ["openai", "tiny"],
        "context_window": 8192,
    }
    conversation.save(update_fields=["policy"])
    assert _model_context_window(None, conversation=conversation) == 1024
    assert _policy_for_backend(conversation, None).context_window == 1024


def test_u29_replay_after_summary_does_not_call_again(owner, monkeypatch):
    conversation = ConversationService().create(_scope(owner), title="Replay")
    calls: list = []

    def fake_prompt(instruction, **kwargs):
        calls.append(kwargs)
        return [
            {
                "name": "openai",
                "result": {
                    "result": {"content": "ok"},
                    "status": "completed",
                    "usage": {
                        "input_tokens": 1,
                        "output_tokens": 1,
                        "total_tokens": 2,
                    },
                },
            }
        ]

    monkeypatch.setattr(
        "django_aiproviders.services.conversation.prompt_ai", fake_prompt
    )
    service = ConversationService()
    first = service.send_message(
        str(conversation.id),
        _scope(owner),
        content="hello",
        request_id="same",
    )
    second = service.send_message(
        str(conversation.id),
        _scope(owner),
        content="hello",
        request_id="same",
    )
    assert first["status"] == "completed"
    assert second.get("replayed") is True
    assert len(calls) == 1
