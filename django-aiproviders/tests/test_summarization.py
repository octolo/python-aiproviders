import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django_aiproviders.models import ConversationSummary, Message
from django_aiproviders.scope import ConversationScope
from django_aiproviders.services.conversation import ConversationService
from django_aiproviders.services.summarization import SummarizationService


@pytest.fixture
def owner(db):
    return User.objects.create_user("owner", password="owner", is_staff=True)


def _scope(user) -> ConversationScope:
    return ConversationScope(owner_id=user.id, scope="")


def _seed(conversation, count: int) -> None:
    for index in range(1, count + 1):
        Message.objects.create(
            conversation=conversation,
            sequence=index,
            role="user" if index % 2 else "assistant",
            content=f"Fact {index}: invoice INV-9 step {index} " + ("x" * 60),
        )
    conversation.version = count + 1
    conversation.save(update_fields=["version"])


def test_compact_keeps_original_messages_and_records_summary(owner, monkeypatch):
    service = ConversationService()
    conversation = service.create(_scope(owner), title="Facture")
    _seed(conversation, 12)
    conversation.policy = {
        "context_window": 900,
        "output_reserve": 40,
        "system_tokens": 16,
        "min_recent_messages": 4,
        "summary_threshold": 0.2,
    }
    conversation.save(update_fields=["policy"])

    def fake_prompt(instruction, **kwargs):
        assert kwargs["intent"] == "conversation_summary"
        assert kwargs["tier"] == "light"
        assert kwargs["first"] is True
        return [
            {
                "name": "openai",
                "result": {
                    "objective": "Track invoice INV-9",
                    "facts": ["Invoice INV-9 is unpaid", "Customer is Ada"],
                    "decisions": [],
                    "open_tasks": ["Send the receipt"],
                    "result": "INV-9",
                },
                "response_time": 0.1,
            }
        ]

    monkeypatch.setattr(
        "django_aiproviders.services.summarization.prompt_ai", fake_prompt
    )
    usage = SummarizationService().compact(conversation, _scope(owner))
    conversation.refresh_from_db()
    summary = ConversationSummary.objects.get(conversation=conversation)

    assert usage is not None
    assert Message.objects.filter(conversation=conversation).count() == 12
    assert summary.covered_from_seq == 1
    assert summary.covered_through_seq < 12
    assert "INV-9" in summary.content
    packed, _meta = SummarizationService().pack_for_turn(
        conversation, _scope(owner), instruction="continue"
    )
    assert packed[0]["content"].startswith("[conversation summary")
    assert all(
        "Fact 1:" not in item["content"]
        for item in packed
        if not item["content"].startswith("[conversation summary")
    )


def test_failed_summary_keeps_previous_coverage(owner, monkeypatch):
    service = ConversationService()
    conversation = service.create(_scope(owner), title="Facture")
    _seed(conversation, 12)
    ConversationSummary.objects.create(
        conversation=conversation,
        covered_from_seq=1,
        covered_through_seq=4,
        content="Objective: keep INV-9",
        status="complete",
    )
    conversation.policy = {
        "context_window": 900,
        "output_reserve": 40,
        "system_tokens": 16,
        "min_recent_messages": 4,
        "summary_threshold": 0.2,
    }
    conversation.save(update_fields=["policy"])

    monkeypatch.setattr(
        "django_aiproviders.services.summarization.prompt_ai",
        lambda *args, **kwargs: [{"name": "openai", "result": {"bad": True}}],
    )
    SummarizationService().compact(conversation, _scope(owner))
    summary = ConversationSummary.objects.get(
        conversation=conversation, status="complete"
    )
    assert summary.covered_through_seq == 4
    assert Message.objects.filter(conversation=conversation).count() == 12


def test_hiding_a_message_invalidates_covering_summary(owner):
    service = ConversationService()
    conversation = service.create(_scope(owner), title="Facture")
    _seed(conversation, 6)
    ConversationSummary.objects.create(
        conversation=conversation,
        covered_from_seq=1,
        covered_through_seq=4,
        content="Objective: keep INV-9",
        status="complete",
    )
    service.hide_message(str(conversation.id), 3, _scope(owner))
    assert (
        ConversationSummary.objects.get(conversation=conversation).status == "invalid"
    )
    assert Message.objects.get(conversation=conversation, sequence=3).status == "hidden"
    assert Message.objects.filter(conversation=conversation).count() == 6


def test_summarize_command_reports_usage(owner, monkeypatch):
    service = ConversationService()
    conversation = service.create(_scope(owner), title="Facture")
    _seed(conversation, 12)
    conversation.policy = {
        "context_window": 900,
        "output_reserve": 40,
        "system_tokens": 16,
        "min_recent_messages": 4,
        "summary_threshold": 0.2,
    }
    conversation.save(update_fields=["policy"])
    monkeypatch.setattr(
        "django_aiproviders.services.summarization.prompt_ai",
        lambda *args, **kwargs: [
            {
                "name": "openai",
                "result": {
                    "objective": "Track invoice INV-9",
                    "facts": ["Invoice INV-9 is unpaid"],
                    "decisions": [],
                    "open_tasks": [],
                    "usage": {
                        "input_tokens": 9,
                        "output_tokens": 4,
                        "total_tokens": 13,
                        "total_cost": None,
                    },
                },
            }
        ],
    )
    call_command("summarize_conversations", conversation=str(conversation.id))
    assert ConversationSummary.objects.filter(conversation=conversation).exists()
    assert Message.objects.filter(conversation=conversation).count() == 12


def test_summarizer_respects_allowed_providers(owner, monkeypatch, settings):
    settings.AIPROVIDERS_ALLOWED_PROVIDERS = ["scaleway"]
    service = ConversationService()
    conversation = service.create(_scope(owner), title="Facture")
    _seed(conversation, 12)
    conversation.policy = {
        "context_window": 900,
        "output_reserve": 40,
        "system_tokens": 16,
        "min_recent_messages": 4,
        "summary_threshold": 0.2,
    }
    conversation.save(update_fields=["policy"])
    seen = {}

    def fake_prompt(instruction, **kwargs):
        seen.update(kwargs)
        return [
            {
                "name": "scaleway",
                "result": {
                    "objective": "Track invoice INV-9",
                    "facts": ["Invoice INV-9 is unpaid"],
                    "decisions": [],
                    "open_tasks": [],
                },
            }
        ]

    monkeypatch.setattr(
        "django_aiproviders.services.summarization.prompt_ai", fake_prompt
    )
    SummarizationService().compact(conversation, _scope(owner), backend="openai")
    assert seen == {}
    SummarizationService().compact(conversation, _scope(owner), backend="scaleway")
    assert seen["allowed_providers"] == ["scaleway"]
    assert seen["first"] is True


def test_purge_command_is_noop_without_retention(owner):
    from django.core.management import call_command
    from django_aiproviders.models import Conversation

    ConversationService().create(_scope(owner), title="Keep")
    call_command("purge_expired_ai_data")
    assert Conversation.objects.count() == 1


def test_stale_summary_version_is_rejected(owner):
    from django_aiproviders.memory import DjangoMemoryStore

    service = ConversationService()
    conversation = service.create(_scope(owner), title="Facture")
    store = DjangoMemoryStore()
    with pytest.raises(ValueError, match="stale"):
        store.save_summary(
            {
                "conversation_id": str(conversation.id),
                "covered_from_seq": 1,
                "covered_through_seq": 2,
                "content": "old",
            },
            expected_version=conversation.version + 5,
            scope=_scope(owner),
        )
