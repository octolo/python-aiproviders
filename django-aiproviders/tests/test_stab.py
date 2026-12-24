from importlib import import_module

import pytest
from django.contrib.auth.models import User
from django_aiproviders.memory import DjangoMemoryStore
from django_aiproviders.models import Conversation, ConversationSummary, Handle, Message
from django_aiproviders.scope import ConversationScope
from django_aiproviders.services.conversation import ConversationService
from django_aiproviders.services.summarization import SummarizationService

prompt_views = import_module("django_aiproviders.views.prompt")


@pytest.fixture
def owner(db):
    return User.objects.create_user("owner", password="owner", is_staff=True)


def _scope(user) -> ConversationScope:
    return ConversationScope(owner_id=user.id, scope="")


def test_prompt_view_passes_settings_allowlist(monkeypatch, settings):
    settings.AIPROVIDERS_ALLOWED_PROVIDERS = ["scaleway"]
    seen = {}

    def fake_prompt(instruction, **kwargs):
        seen.update(kwargs)
        return []

    monkeypatch.setattr(prompt_views, "prompt_ai", fake_prompt)
    prompt_views._run_prompt("hello", [], None, False, {})
    assert seen["allowed_providers"] == ["scaleway"]
    assert seen["first"] is False


def test_empty_settings_allowlist_is_forwarded(owner, monkeypatch, settings):
    settings.AIPROVIDERS_ALLOWED_PROVIDERS = []
    seen = {}

    def fake_prompt(*args, **kwargs):
        seen.update(kwargs)
        return [
            {
                "name": "openai",
                "result": {"result": {"content": "pong"}},
                "response_time": 0.1,
            }
        ]

    monkeypatch.setattr(
        "django_aiproviders.services.conversation.prompt_ai", fake_prompt
    )
    service = ConversationService()
    conversation = service.create(_scope(owner))
    service.send_message(
        str(conversation.id),
        _scope(owner),
        content="hello",
        request_id="empty-allow",
    )
    assert seen["allowed_providers"] == []


def test_save_summary_locks_and_rejects_stale_coverage(owner):
    service = ConversationService()
    conversation = service.create(_scope(owner), title="Facture")
    store = DjangoMemoryStore()
    ConversationSummary.objects.create(
        conversation=conversation,
        covered_from_seq=1,
        covered_through_seq=4,
        content="first",
        status="complete",
    )
    with pytest.raises(ValueError, match="stale"):
        store.save_summary(
            {
                "conversation_id": str(conversation.id),
                "covered_from_seq": 1,
                "covered_through_seq": 6,
                "content": "second",
                "expected_covered_through": 2,
            },
            expected_version=conversation.version,
            scope=_scope(owner),
        )
    assert ConversationSummary.objects.filter(conversation=conversation).count() == 1


def test_compact_respects_threshold_unless_forced(owner, monkeypatch):
    service = ConversationService()
    conversation = service.create(_scope(owner), title="Facture")
    for index in range(1, 13):
        Message.objects.create(
            conversation=conversation,
            sequence=index,
            role="user" if index % 2 else "assistant",
            content=f"short {index}",
        )
    conversation.policy = {
        "context_window": 8192,
        "min_recent_messages": 4,
        "summary_threshold": 0.9,
    }
    conversation.save(update_fields=["policy"])
    calls = {"count": 0}

    def fake_prompt(*args, **kwargs):
        calls["count"] += 1
        return [
            {
                "name": "openai",
                "result": {
                    "objective": "Track facts",
                    "facts": ["short"],
                    "decisions": [],
                    "open_tasks": [],
                },
            }
        ]

    monkeypatch.setattr(
        "django_aiproviders.services.summarization.prompt_ai", fake_prompt
    )
    assert SummarizationService().compact(conversation, _scope(owner)) is None
    assert calls["count"] == 0
    usage = SummarizationService().compact(conversation, _scope(owner), force=True)
    assert usage is not None
    assert calls["count"] == 1


def test_turn_status_preserves_max_steps(owner, monkeypatch):
    monkeypatch.setattr(
        "django_aiproviders.services.conversation.prompt_ai",
        lambda *args, **kwargs: [
            {
                "name": "openai",
                "result": {
                    "result": {"content": "partial"},
                    "status": "max_steps",
                    "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
                },
                "response_time": 0.1,
            }
        ],
    )
    service = ConversationService()
    conversation = service.create(_scope(owner))
    result = service.send_message(
        str(conversation.id),
        _scope(owner),
        content="hello",
        request_id="max-steps",
    )
    handle = Handle.objects.get(request_id="max-steps")
    assert result["status"] == "max_steps"
    assert handle.status == "max_steps"
    conversation.refresh_from_db()
    assert conversation.status == "idle"


def test_idempotent_replay_returns_original_without_second_call(owner, monkeypatch):
    calls = {"count": 0}

    def fake_prompt(*args, **kwargs):
        calls["count"] += 1
        return [
            {
                "name": "openai",
                "result": {"result": {"content": "pong"}},
                "response_time": 0.1,
            }
        ]

    monkeypatch.setattr(
        "django_aiproviders.services.conversation.prompt_ai", fake_prompt
    )
    service = ConversationService()
    conversation = service.create(_scope(owner))
    first = service.send_message(
        str(conversation.id),
        _scope(owner),
        content="hello",
        request_id="same-turn",
    )
    second = service.send_message(
        str(conversation.id),
        _scope(owner),
        content="hello",
        request_id="same-turn",
    )
    assert calls["count"] == 1
    assert second["replayed"] is True
    assert second["content"] == first["content"]
    assert Message.objects.filter(conversation=conversation).count() == 2


def test_stale_worker_does_not_unlock_a_newer_run(owner):
    service = ConversationService()
    conversation = service.create(_scope(owner))
    Conversation.objects.filter(pk=conversation.pk).update(status="running")
    Handle.objects.create(
        instruction="new",
        conversation_ref=conversation,
        run_id="new-run",
        status="running",
        model_name="gpt",
    )
    service._unlock(conversation, status="idle", run_id="old-run")
    conversation.refresh_from_db()
    assert conversation.status == "running"


def test_summarizer_refuses_incompatible_json_backend(owner, monkeypatch):
    service = ConversationService()
    conversation = service.create(_scope(owner), title="Facture")
    for index in range(1, 13):
        Message.objects.create(
            conversation=conversation,
            sequence=index,
            role="user" if index % 2 else "assistant",
            content=f"Fact {index} " + ("x" * 80),
        )
    conversation.policy = {
        "context_window": 400,
        "output_reserve": 20,
        "system_tokens": 16,
        "min_recent_messages": 4,
        "summary_threshold": 0.1,
    }
    conversation.save(update_fields=["policy"])
    seen = {}

    class FakeLlama:
        name = "llama"
        available_formats = ["text"]

        def capabilities(self):
            return frozenset({"chat"})

    monkeypatch.setattr(
        "django_aiproviders.services.summarization.get_ai_provider",
        lambda *args, **kwargs: FakeLlama(),
    )

    def fake_prompt(*args, **kwargs):
        seen.update(kwargs)
        raise AssertionError("incompatible summarizer must not be called")

    monkeypatch.setattr(
        "django_aiproviders.services.summarization.prompt_ai", fake_prompt
    )
    usage = SummarizationService().compact(
        conversation, _scope(owner), backend="llama", force=True
    )
    assert usage is None
    assert seen == {}


def test_hide_message_invalidates_summary_under_lock(owner):
    service = ConversationService()
    conversation = service.create(_scope(owner), title="Facture")
    Message.objects.create(
        conversation=conversation, sequence=1, role="user", content="secret"
    )
    ConversationSummary.objects.create(
        conversation=conversation,
        covered_from_seq=1,
        covered_through_seq=1,
        content="Objective: secret",
        status="complete",
    )
    service.hide_message(str(conversation.id), 1, _scope(owner))
    assert (
        ConversationSummary.objects.get(conversation=conversation).status == "invalid"
    )
