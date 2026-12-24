import json
from importlib import import_module

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse
from django_aiproviders.models import Conversation, Handle, Message

prompt_views = import_module("django_aiproviders.views.prompt")


@pytest.fixture
def staff_client(client, db):
    user = User.objects.create_user("staff", password="staff", is_staff=True)
    client.force_login(user)
    return client, user


def _fake_prompt(monkeypatch, content="pong"):
    class FakeProvider:
        default_model = "gpt-4.1-mini"

        def response(self, *args, **kwargs):
            return json.dumps(
                {
                    "result": {"content": content},
                    "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
                }
            )

    monkeypatch.setattr(
        "django_aiproviders.services.conversation.prompt_ai",
        lambda *args, **kwargs: [
            {
                "name": "openai",
                "provider": FakeProvider(),
                "result": {
                    "result": {"content": content},
                    "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
                },
                "response_time": 0.1,
            }
        ],
    )


def test_conversation_routes_require_staff(client):
    response = client.get(reverse("aiproviders_conversations"))
    assert response.status_code == 302


@pytest.mark.django_db
def test_conversation_post_requires_csrf(staff_client):
    _client, user = staff_client
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(user)
    denied = csrf_client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"title": "CSRF"}),
        content_type="application/json",
    )
    assert denied.status_code == 403
    listed = csrf_client.get(reverse("aiproviders_conversations"))
    assert listed.status_code == 200
    csrf_client.get(reverse("aiproviders_assistant"))
    token = csrf_client.cookies["csrftoken"].value
    allowed = csrf_client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"title": "CSRF"}),
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
    )
    assert allowed.status_code == 201
    conversation_id = allowed.json()["id"]
    denied_turn = csrf_client.post(
        reverse("aiproviders_conversation_messages", args=[conversation_id]),
        data=json.dumps({"content": "Sans jeton", "request_id": "csrf-turn"}),
        content_type="application/json",
    )
    assert denied_turn.status_code == 403


def test_owner_can_create_send_and_reload_messages(staff_client, monkeypatch):
    client, user = staff_client
    _fake_prompt(monkeypatch)
    created = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"title": "Facture"}),
        content_type="application/json",
    )
    assert created.status_code == 201
    conversation_id = created.json()["id"]

    sent = client.post(
        reverse("aiproviders_conversation_messages", args=[conversation_id]),
        data=json.dumps({"content": "analyse", "request_id": "req-1"}),
        content_type="application/json",
    )
    assert sent.status_code == 200
    assert sent.json()["content"] == "pong"

    listed = client.get(
        reverse("aiproviders_conversation_messages", args=[conversation_id])
    )
    roles = [item["role"] for item in listed.json()["messages"]]
    assert roles == ["user", "assistant"]
    conversation = Conversation.objects.get(pk=conversation_id)
    assert conversation.owner_id == user.id
    handle = Handle.objects.get()
    assert handle.conversation_ref_id == conversation.id
    assert handle.request_id == "req-1"
    assert Message.objects.filter(conversation=conversation).count() == 2


def test_request_id_is_idempotent(staff_client, monkeypatch):
    client, _user = staff_client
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
    conversation_id = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({}),
        content_type="application/json",
    ).json()["id"]
    url = reverse("aiproviders_conversation_messages", args=[conversation_id])
    first = client.post(
        url,
        data=json.dumps({"content": "hello", "request_id": "same"}),
        content_type="application/json",
    )
    second = client.post(
        url,
        data=json.dumps({"content": "hello", "request_id": "same"}),
        content_type="application/json",
    )
    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["replayed"] is True
    assert calls["count"] == 1
    assert Message.objects.count() == 2


def test_another_staff_user_cannot_read_or_continue(staff_client, client, monkeypatch):
    owner_client, _owner = staff_client
    _fake_prompt(monkeypatch)
    conversation_id = owner_client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"title": "Privé"}),
        content_type="application/json",
    ).json()["id"]
    other = User.objects.create_user("other", password="other", is_staff=True)
    client.force_login(other)

    detail = client.get(reverse("aiproviders_conversation", args=[conversation_id]))
    messages = client.get(
        reverse("aiproviders_conversation_messages", args=[conversation_id])
    )
    sent = client.post(
        reverse("aiproviders_conversation_messages", args=[conversation_id]),
        data=json.dumps({"content": "steal", "request_id": "x"}),
        content_type="application/json",
    )
    assert detail.status_code == 404
    assert messages.status_code == 404
    assert sent.status_code == 404
    assert Message.objects.count() == 0


def test_legacy_prompt_json_includes_deprecation(staff_client, monkeypatch):
    client, _user = staff_client
    monkeypatch.setattr(
        prompt_views,
        "prompt_ai",
        lambda *args, **kwargs: [],
    )
    response = client.post(
        reverse("aiproviders_prompt"),
        data=json.dumps({"q": "hello"}),
        content_type="application/json",
    )
    assert response.status_code == 200
    assert "conversations" in response.json()["deprecated"]


def test_messages_are_paginated_in_sequence(staff_client, monkeypatch):
    client, _user = staff_client
    _fake_prompt(monkeypatch)
    conversation_id = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({}),
        content_type="application/json",
    ).json()["id"]
    conversation = Conversation.objects.get(pk=conversation_id)
    for index in range(1, 6):
        Message.objects.create(
            conversation=conversation,
            sequence=index,
            role="user" if index % 2 else "assistant",
            content=f"m{index}",
        )
    first = client.get(
        reverse("aiproviders_conversation_messages", args=[conversation_id]),
        {"limit": 2},
    )
    second = client.get(
        reverse("aiproviders_conversation_messages", args=[conversation_id]),
        {"limit": 2, "after_seq": first.json()["next_after_seq"]},
    )
    assert [item["sequence"] for item in first.json()["messages"]] == [1, 2]
    assert [item["sequence"] for item in second.json()["messages"]] == [3, 4]


def test_backend_can_change_on_the_next_turn(staff_client, monkeypatch):
    client, _user = staff_client
    seen = []

    def fake_prompt(*args, **kwargs):
        seen.append(kwargs.get("attribute_search"))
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
    conversation_id = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({}),
        content_type="application/json",
    ).json()["id"]
    url = reverse("aiproviders_conversation_messages", args=[conversation_id])
    client.post(
        url,
        data=json.dumps({"content": "one", "request_id": "a", "bck": "openai"}),
        content_type="application/json",
    )
    client.post(
        url,
        data=json.dumps({"content": "two", "request_id": "b", "bck": "scaleway"}),
        content_type="application/json",
    )
    assert seen == [{"name": "openai"}, {"name": "scaleway"}]


def test_export_returns_owned_messages(staff_client, monkeypatch):
    client, _user = staff_client
    _fake_prompt(monkeypatch)
    conversation_id = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"title": "Export"}),
        content_type="application/json",
    ).json()["id"]
    client.post(
        reverse("aiproviders_conversation_messages", args=[conversation_id]),
        data=json.dumps({"content": "hello", "request_id": "exp-1"}),
        content_type="application/json",
    )
    exported = client.get(
        reverse("aiproviders_conversation_export", args=[conversation_id])
    )
    assert exported.status_code == 200
    assert exported.json()["conversation"]["title"] == "Export"
    assert len(exported.json()["messages"]) == 2


def test_default_turn_uses_fallback_not_all_providers(staff_client, monkeypatch):
    client, _user = staff_client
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
    conversation_id = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({}),
        content_type="application/json",
    ).json()["id"]
    client.post(
        reverse("aiproviders_conversation_messages", args=[conversation_id]),
        data=json.dumps({"content": "hello", "request_id": "first-default"}),
        content_type="application/json",
    )
    assert seen["first"] is True


def test_running_conversation_returns_conflict(staff_client, monkeypatch):
    client, _user = staff_client
    _fake_prompt(monkeypatch)
    conversation_id = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({}),
        content_type="application/json",
    ).json()["id"]
    Conversation.objects.filter(pk=conversation_id).update(status="running")
    response = client.post(
        reverse("aiproviders_conversation_messages", args=[conversation_id]),
        data=json.dumps({"content": "again", "request_id": "conflict-1"}),
        content_type="application/json",
    )
    assert response.status_code == 409
    assert Message.objects.count() == 0


def test_conversation_quota_is_enforced(staff_client, settings):
    client, _user = staff_client
    settings.AIPROVIDERS_MAX_CONVERSATIONS_PER_USER = 1
    first = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"title": "one"}),
        content_type="application/json",
    )
    second = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"title": "two"}),
        content_type="application/json",
    )
    assert first.status_code == 201
    assert second.status_code == 403
    assert Conversation.objects.count() == 1


def test_handle_stores_ordered_traces(staff_client, monkeypatch):
    client, _user = staff_client

    monkeypatch.setattr(
        "django_aiproviders.services.conversation.prompt_ai",
        lambda *args, **kwargs: [
            {
                "name": "openai",
                "result": {
                    "result": {"content": "pong"},
                    "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
                    "traces": [
                        {"order": 1, "intent": "planner", "provider": "openai"},
                        {"order": 2, "intent": "chat", "provider": "openai"},
                    ],
                },
                "response_time": 0.1,
            }
        ],
    )
    conversation_id = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({}),
        content_type="application/json",
    ).json()["id"]
    client.post(
        reverse("aiproviders_conversation_messages", args=[conversation_id]),
        data=json.dumps({"content": "hello", "request_id": "trace-1"}),
        content_type="application/json",
    )
    handle = Handle.objects.get()
    assert [item["order"] for item in handle.response["traces"]] == [1, 2]
    assert list(handle.steps.values_list("order", "intent")) == [
        (1, "planner"),
        (2, "chat"),
    ]


def test_model_light_can_come_from_django_settings(settings):
    from aiproviders.providers.openai import OpenAIProvider
    from django_providerkit.apps import _django_settings_resolver
    from providerkit.kit.config import ConfigMixin

    settings.PROVIDERKIT_PROVIDERS_CONFIG = {"openai": {"MODEL_LIGHT": "django-mini"}}
    ConfigMixin.register_config_resolver(_django_settings_resolver)
    provider = OpenAIProvider()
    provider._models_cache = [{"id": "django-mini"}, {"id": "gpt-4.1"}]
    assert provider.model_for("light") == "django-mini"
