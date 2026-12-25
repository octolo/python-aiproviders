"""Django regressions for permissions, snapshots, and idempotence."""

from __future__ import annotations

import json
from importlib.resources import files

import pytest
from aiproviders.definitions import DefinitionRef, DefinitionScope
from aiproviders.definitions.exceptions import DefinitionUnavailableError
from django.contrib import admin
from django.contrib.auth.models import Permission, User
from django.urls import reverse
from django_aiproviders.admin.handle import HandleAdmin
from django_aiproviders.models import (
    AssistantProfile,
    Conversation,
    DefinitionStatus,
    Handle,
    Message,
)
from django_aiproviders.registry import DjangoRegistry
from django_aiproviders.scope import ConversationScope
from django_aiproviders.services.assistants import public_catalog
from django_aiproviders.services.conversation import (
    ConversationConflict,
    ConversationService,
)
from django_aiproviders.services.definitions import DefinitionService
from django_aiproviders.services.summarization import (
    SummarizationService,
    _policy_for_backend,
)


def _load_default(kind: str, name: str) -> dict:
    raw = (
        files("aiproviders.definitions")
        .joinpath("defaults", kind, name)
        .read_text(encoding="utf-8")
    )
    return json.loads(raw)


def _legal_bundle() -> dict:
    return {
        "schema_version": 1,
        "skills": [
            _load_default("skills", "contract_analysis.json"),
            _load_default("skills", "legal_drafting.json"),
        ],
        "roles": [_load_default("roles", "lawyer.json")],
        "profiles": [_load_default("profiles", "legal_assistant.json")],
    }


def _scope(user) -> ConversationScope:
    return ConversationScope(owner_id=user.id, scope="")


def _grant_use_profile(user) -> None:
    perm = Permission.objects.get(
        content_type__app_label="django_aiproviders", codename="use_profile"
    )
    user.user_permissions.add(perm)


@pytest.fixture
def staff_client(client, db):
    user = User.objects.create_user("plan3-staff", password="staff", is_staff=True)
    client.force_login(user)
    return client, user


def _fake_prompt(monkeypatch, calls: list):
    def fake_prompt(instruction, **kwargs):
        calls.append({"instruction": instruction, **kwargs})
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


@pytest.mark.django_db
def test_r25_revoked_profile_permission_blocks_the_next_turn(
    staff_client, settings, monkeypatch
):
    client, user = staff_client
    settings.AIPROVIDERS_PROFILE_PERMISSION = "django_aiproviders.use_profile"
    _grant_use_profile(user)
    DefinitionService().import_bundle(_legal_bundle(), namespace="default")
    calls: list = []
    _fake_prompt(monkeypatch, calls)
    created = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"assistant_profile": "legal_assistant@1"}),
        content_type="application/json",
    )
    assert created.status_code == 201
    conversation_id = created.json()["id"]
    url = reverse("aiproviders_conversation_messages", args=[conversation_id])
    first = client.post(
        url,
        data=json.dumps(
            {
                "content": "Premier tour",
                "request_id": "turn-1",
                "skill": "none",
            }
        ),
        content_type="application/json",
    )
    assert first.status_code == 200
    user.user_permissions.clear()
    user = User.objects.get(pk=user.pk)
    client.force_login(user)
    second = client.post(
        url,
        data=json.dumps(
            {
                "content": "Deuxieme tour",
                "request_id": "turn-2",
                "skill": "none",
            }
        ),
        content_type="application/json",
    )
    assert second.status_code == 403
    assert len(calls) == 1
    history = client.get(url)
    assert history.status_code == 200
    assert history.json()["count"] >= 1


@pytest.mark.django_db
def test_r32_first_turn_sends_empty_history_and_single_instruction(
    staff_client, monkeypatch
):
    _client, user = staff_client
    calls: list = []
    _fake_prompt(monkeypatch, calls)
    conversation = ConversationService().create(_scope(user), title="Vide")
    ConversationService().send_message(
        str(conversation.id),
        _scope(user),
        content="Bonjour unique",
        request_id="first",
    )
    assert len(calls) == 1
    assert calls[0]["instruction"] == "Bonjour unique"
    history = calls[0].get("conversation") or []
    assert history == []
    packed = json.dumps(history)
    assert packed.count("Bonjour unique") == 0


@pytest.mark.django_db
def test_r32_second_turn_keeps_previous_history_without_duplicating_current(
    staff_client, monkeypatch
):
    _client, user = staff_client
    calls: list = []
    _fake_prompt(monkeypatch, calls)
    service = ConversationService()
    conversation = service.create(_scope(user), title="Suite")
    service.send_message(
        str(conversation.id), _scope(user), content="Un", request_id="a"
    )
    service.send_message(
        str(conversation.id), _scope(user), content="Deux", request_id="b"
    )
    second = calls[1]
    history = second.get("conversation") or []
    contents = [item["content"] for item in history]
    assert "Un" in contents
    assert contents.count("Deux") == 0
    assert second["instruction"] == "Deux"


@pytest.mark.django_db
def test_r37_same_request_id_with_different_backend_is_conflict(
    staff_client, monkeypatch
):
    _client, user = staff_client
    calls: list = []
    _fake_prompt(monkeypatch, calls)
    service = ConversationService()
    conversation = service.create(_scope(user), title="Idem")
    first = service.send_message(
        str(conversation.id),
        _scope(user),
        content="hello",
        request_id="same",
        backend="openai",
    )
    assert first["status"] == "completed"
    with pytest.raises(ConversationConflict):
        service.send_message(
            str(conversation.id),
            _scope(user),
            content="hello",
            request_id="same",
            backend="scaleway",
        )
    assert len(calls) == 1


@pytest.mark.django_db
def test_r38_identical_replay_does_not_consume_quota(
    staff_client, monkeypatch, settings
):
    _client, user = staff_client
    calls: list = []
    _fake_prompt(monkeypatch, calls)
    service = ConversationService()
    conversation = service.create(_scope(user), title="Quota")
    first = service.send_message(
        str(conversation.id),
        _scope(user),
        content="hello",
        request_id="replay-1",
    )
    settings.AIPROVIDERS_MAX_MESSAGES_PER_CONVERSATION = 2
    replay = service.send_message(
        str(conversation.id),
        _scope(user),
        content="hello",
        request_id="replay-1",
    )
    assert replay["replayed"] is True
    assert replay["handle_id"] == first["handle_id"]
    assert len(calls) == 1
    assert Handle.objects.filter(conversation_ref=conversation).count() == 1


@pytest.mark.django_db
def test_r33_hide_is_rejected_while_a_run_is_active(staff_client):
    _client, user = staff_client
    service = ConversationService()
    conversation = service.create(_scope(user), title="Lock")
    Message.objects.create(
        conversation=conversation, sequence=1, role="user", content="secret"
    )
    Conversation.objects.filter(pk=conversation.pk).update(status="running")
    with pytest.raises(ConversationConflict):
        service.hide_message(str(conversation.id), 1, _scope(user))


@pytest.mark.django_db
def test_pack_for_turn_treats_empty_snapshot_as_empty(staff_client):
    _client, user = staff_client
    conversation = ConversationService().create(_scope(user), title="Snap")
    Message.objects.create(
        conversation=conversation, sequence=1, role="user", content="courant"
    )
    packed, _meta = SummarizationService().pack_for_turn(
        conversation,
        _scope(user),
        instruction="courant",
        messages=[],
        through_seq=0,
    )
    assert packed == []


@pytest.mark.django_db
def test_r26_other_scope_cannot_read_catalog_or_traces(staff_client, monkeypatch):
    client, _user = staff_client
    calls: list = []
    _fake_prompt(monkeypatch, calls)
    DefinitionService().import_bundle(_legal_bundle(), namespace="default")
    created = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"assistant_profile": "legal_assistant@1"}),
        content_type="application/json",
    )
    conversation_id = created.json()["id"]
    url = reverse("aiproviders_conversation_messages", args=[conversation_id])
    sent = client.post(
        url,
        data=json.dumps(
            {"content": "Bonjour", "request_id": "scope-1", "skill": "none"}
        ),
        content_type="application/json",
    )
    assert sent.status_code == 200
    handle = Handle.objects.get(request_id="scope-1")
    other = User.objects.create_user("other-plan3", password="other", is_staff=True)
    client.force_login(other)
    hidden = client.get(reverse("aiproviders_conversation", args=[conversation_id]))
    assert hidden.status_code == 404
    traces = client.get(reverse("aiproviders_run", args=[handle.run_id]))
    assert traces.status_code == 404
    export = client.get(
        reverse("aiproviders_conversation_export", args=[conversation_id])
    )
    assert export.status_code == 404


@pytest.mark.django_db
def test_r27_local_shadow_does_not_change_a_pinned_profile(staff_client):
    _client, user = staff_client
    DefinitionService().import_bundle(_legal_bundle(), namespace="builtin")
    conversation = ConversationService().create(
        _scope(user), assistant_profile="legal_assistant@1"
    )
    shadow = _legal_bundle()
    shadow["roles"][0]["description"] = "Role local different"
    DefinitionService().import_bundle(shadow, namespace="default")
    conversation.refresh_from_db()
    assert conversation.profile_version == 1
    assert conversation.role_digest
    pinned = conversation.assistant_profile
    assert pinned.namespace == "builtin"


@pytest.mark.django_db
def test_r28_retired_definition_is_hidden_even_with_a_warm_cache(staff_client):
    client, _user = staff_client
    DefinitionService().import_bundle(_legal_bundle(), namespace="default")
    general = {
        "schema_version": 1,
        "skills": [_load_default("skills", "general_chat.json")],
        "roles": [_load_default("roles", "assistant.json")],
        "profiles": [_load_default("profiles", "general_assistant.json")],
    }
    DefinitionService().import_bundle(general, namespace="default")
    registry = DjangoRegistry()
    scope = DefinitionScope(namespace="default", include_builtin=False)
    registry.get_profile(DefinitionRef("legal_assistant", 1), scope=scope)
    AssistantProfile.objects.filter(
        namespace="default", slug="legal_assistant", version=1
    ).update(status=DefinitionStatus.RETIRED, is_active=False)
    with pytest.raises(DefinitionUnavailableError):
        registry.get_profile(DefinitionRef("legal_assistant", 1), scope=scope)
    catalog = public_catalog("default")
    slugs = {item["slug"] for item in catalog}
    assert "legal_assistant" not in slugs
    assert "general_assistant" in slugs
    listed = client.get(reverse("aiproviders_profiles"))
    assert listed.status_code == 200
    assert any(
        item["slug"] == "general_assistant" for item in listed.json()["profiles"]
    )


@pytest.mark.django_db
def test_r31_secret_sentinel_is_absent_from_handle_and_http(staff_client, monkeypatch):
    client, user = staff_client
    calls: list = []
    _fake_prompt(monkeypatch, calls)
    conversation = ConversationService().create(_scope(user), title="Secret")
    ConversationService().send_message(
        str(conversation.id),
        _scope(user),
        content="hello",
        request_id="secret-1",
        context={"api_key": "SENTINEL-SECRET-KEY", "note": "visible"},
    )
    handle = Handle.objects.get(request_id="secret-1")
    encoded = json.dumps(
        {"context": handle.context, "response": handle.response, "error": handle.error}
    )
    assert "SENTINEL-SECRET-KEY" not in encoded
    history = client.get(
        reverse("aiproviders_conversation_messages", args=[conversation.id])
    )
    assert "SENTINEL-SECRET-KEY" not in history.content.decode()


@pytest.mark.django_db
def test_r34_model_window_caps_the_configured_context(staff_client, monkeypatch):
    _client, user = staff_client
    conversation = ConversationService().create(_scope(user), title="Window")
    conversation.policy = {"context_window": 8192}
    conversation.save(update_fields=["policy"])

    class Spec:
        context_window = 1024

    class FakeProvider:
        name = "tiny"

        def get_model_spec(self):
            return Spec()

    monkeypatch.setattr(
        "django_aiproviders.services.summarization.get_ai_provider",
        lambda *args, **kwargs: FakeProvider(),
    )
    policy = _policy_for_backend(conversation, "tiny")
    assert policy.context_window == 1024


@pytest.mark.django_db
def test_r35_summary_is_not_called_for_a_forbidden_backend(staff_client, monkeypatch):
    _client, user = staff_client
    conversation = ConversationService().create(_scope(user), title="Sum")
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
        "allowed_providers": ["allowed"],
    }
    conversation.save(update_fields=["policy"])
    seen = {}

    def fake_prompt(*args, **kwargs):
        seen.update(kwargs)
        raise AssertionError("forbidden summarizer must not be called")

    monkeypatch.setattr(
        "django_aiproviders.services.summarization.prompt_ai", fake_prompt
    )
    usage = SummarizationService().compact(
        conversation, _scope(user), backend="blocked", force=True
    )
    assert usage is None
    assert seen == {}


@pytest.mark.django_db
def test_r36_summary_usage_is_persisted_on_the_summary_row(staff_client, monkeypatch):
    _client, user = staff_client
    conversation = ConversationService().create(_scope(user), title="Usage")
    for index in range(1, 13):
        Message.objects.create(
            conversation=conversation,
            sequence=index,
            role="user" if index % 2 else "assistant",
            content=f"Fact {index} " + ("x" * 40),
        )
    conversation.policy = {
        "context_window": 400,
        "output_reserve": 20,
        "system_tokens": 16,
        "min_recent_messages": 4,
        "summary_threshold": 0.1,
        "max_tokens": 4000,
    }
    conversation.save(update_fields=["policy"])

    def fake_prompt(*args, **kwargs):
        return [
            {
                "name": "openai",
                "result": {
                    "objective": "resume",
                    "facts": ["Fact 1"],
                    "decisions": [],
                    "open_tasks": [],
                    "preferences": [],
                    "result": "resume",
                    "usage": {
                        "input_tokens": 11,
                        "output_tokens": 7,
                        "total_tokens": 18,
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
    usage = SummarizationService().compact(
        conversation, _scope(user), backend="openai", force=True
    )
    assert usage["total_tokens"] == 18
    summary = conversation.summaries.order_by("-created_at").first()
    assert summary is not None
    assert summary.usage["total_tokens"] == 18
    assert summary.usage.get("total_cost") is None


@pytest.mark.django_db
def test_r37_same_request_id_with_different_context_is_conflict(
    staff_client, monkeypatch
):
    _client, user = staff_client
    calls: list = []
    _fake_prompt(monkeypatch, calls)
    service = ConversationService()
    conversation = service.create(_scope(user), title="Ctx")
    service.send_message(
        str(conversation.id),
        _scope(user),
        content="hello",
        request_id="ctx-1",
        context={"topic": "a"},
    )
    with pytest.raises(ConversationConflict):
        service.send_message(
            str(conversation.id),
            _scope(user),
            content="hello",
            request_id="ctx-1",
            context={"topic": "b"},
        )
    assert len(calls) == 1


@pytest.mark.django_db
def test_r38_replay_still_requires_current_profile_permission(
    staff_client, monkeypatch, settings
):
    client, user = staff_client
    settings.AIPROVIDERS_PROFILE_PERMISSION = "django_aiproviders.use_profile"
    _grant_use_profile(user)
    DefinitionService().import_bundle(_legal_bundle(), namespace="default")
    calls: list = []
    _fake_prompt(monkeypatch, calls)
    created = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"assistant_profile": "legal_assistant@1"}),
        content_type="application/json",
    )
    url = reverse("aiproviders_conversation_messages", args=[created.json()["id"]])
    payload = {
        "content": "Premier tour",
        "request_id": "replay-perm",
        "skill": "none",
    }
    first = client.post(url, data=json.dumps(payload), content_type="application/json")
    assert first.status_code == 200
    user.user_permissions.clear()
    user = User.objects.get(pk=user.pk)
    client.force_login(user)
    replay = client.post(url, data=json.dumps(payload), content_type="application/json")
    assert replay.status_code == 403
    assert len(calls) == 1


@pytest.mark.django_db
def test_handle_admin_shows_unknown_cost_instead_of_zero(staff_client):
    _client, _user = staff_client
    handle = Handle.objects.create(
        instruction="cout",
        conversation="",
        context={},
        provider="openai",
        model_name="gpt-4.1",
        response={"raw": {"usage": {"total_tokens": 4, "total_cost": None}}},
        status="completed",
    )
    assert HandleAdmin(Handle, admin.site).known_cost(handle) == "unknown"


@pytest.mark.django_db
def test_finalize_failure_marks_the_run_failed_and_unlocks(staff_client, monkeypatch):
    _client, user = staff_client
    calls: list = []
    _fake_prompt(monkeypatch, calls)
    service = ConversationService()
    conversation = service.create(_scope(user), title="Finalize")

    def boom(*args, **kwargs):
        raise RuntimeError("finalize interrupted")

    monkeypatch.setattr(ConversationService, "_commit_turn", boom)
    with pytest.raises(RuntimeError, match="finalize interrupted"):
        service.send_message(
            str(conversation.id),
            _scope(user),
            content="hello",
            request_id="finalize-fail",
        )
    conversation.refresh_from_db()
    handle = Handle.objects.get(request_id="finalize-fail")
    assert conversation.status == "idle"
    assert handle.status == "failed"
    assert (
        Message.objects.filter(conversation=conversation, role="assistant").count() == 0
    )
    monkeypatch.undo()
    _fake_prompt(monkeypatch, calls)
    retry = ConversationService().send_message(
        str(conversation.id),
        _scope(user),
        content="again",
        request_id="finalize-retry",
    )
    assert retry["status"] == "completed"
    assert len(calls) == 2
