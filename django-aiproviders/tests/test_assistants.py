import json
from importlib.resources import files

import pytest
from aiproviders.definitions import DefinitionRef
from django.contrib.auth.models import Permission, User
from django.test import Client
from django.urls import reverse
from django_aiproviders.memory import ConversationAccessError
from django_aiproviders.models import Conversation, Handle, Skill
from django_aiproviders.scope import ConversationScope
from django_aiproviders.services.conversation import (
    ConversationConflict,
    ConversationService,
)
from django_aiproviders.services.definitions import (
    DefinitionService,
    load_builtin_bundle,
)
from django_aiproviders.services.summarization import SummarizationService


def _load_default(kind: str, name: str) -> dict:
    raw = (
        files("aiproviders.definitions")
        .joinpath("defaults", kind, name)
        .read_text(encoding="utf-8")
    )
    return json.loads(raw)


def _import_builtins() -> None:
    DefinitionService().import_bundle(
        load_builtin_bundle(), namespace="builtin", source="builtin"
    )


@pytest.fixture
def staff_client(client, db):
    user = User.objects.create_user("staff", password="staff", is_staff=True)
    client.force_login(user)
    return client, user


def _scope(user) -> ConversationScope:
    return ConversationScope(owner_id=user.id, scope="")


def _fake_business_prompt(monkeypatch, *, skill_slug: str, content: str = "rapport"):
    seen = {}

    def fake_prompt(instruction, **kwargs):
        seen["instruction"] = instruction
        seen.update(kwargs)
        skill = kwargs.get("skill")
        selected = skill_slug
        if skill not in (None, "", "auto"):
            selected = str(skill).split("@", 1)[0]
        if kwargs.get("skill_input") in (None, {}) and selected == "contract_analysis":
            return [
                {
                    "name": "openai",
                    "result": {
                        "result": {"missing": ["document"], "required": ["document"]},
                        "status": "requires_input",
                        "assistant_profile": {
                            "slug": "legal_assistant",
                            "version": 1,
                        },
                        "role": {"slug": "lawyer", "version": 1},
                        "skill": {"slug": "contract_analysis", "version": 1},
                        "skill_selection": {"mode": "explicit", "confidence": None},
                        "usage": {
                            "input_tokens": 0,
                            "output_tokens": 0,
                            "total_tokens": 0,
                        },
                    },
                    "response_time": 0.1,
                }
            ]
        return [
            {
                "name": "openai",
                "result": {
                    "result": {"content": content},
                    "status": "completed",
                    "assistant_profile": {"slug": "legal_assistant", "version": 1},
                    "role": {"slug": "lawyer", "version": 1},
                    "skill": {"slug": selected, "version": 1},
                    "skill_selection": {
                        "mode": "auto" if skill in (None, "auto") else "explicit",
                        "confidence": 0.9,
                    },
                    "usage": {
                        "input_tokens": 3,
                        "output_tokens": 2,
                        "total_tokens": 5,
                    },
                    "traces": [
                        {
                            "order": 1,
                            "intent": "skill_selector",
                            "provider": "openai",
                            "model": "light",
                        },
                        {
                            "order": 2,
                            "intent": "extract",
                            "provider": "openai",
                            "model": "light",
                            "skill_step_id": "clauses",
                        },
                    ],
                },
                "response_time": 0.1,
            }
        ]

    monkeypatch.setattr(
        "django_aiproviders.services.conversation.prompt_ai", fake_prompt
    )
    return seen


@pytest.mark.django_db
def test_create_pins_exact_profile_and_role(staff_client):
    client, _user = staff_client
    _import_builtins()
    created = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps(
            {
                "title": "Contrat",
                "assistant_profile": {"slug": "legal_assistant", "version": 1},
            }
        ),
        content_type="application/json",
    )
    assert created.status_code == 201
    payload = created.json()
    assert payload["assistant_profile"]["slug"] == "legal_assistant"
    assert payload["assistant_profile"]["version"] == 1
    assert payload["role"]["slug"] == "lawyer"
    conversation = Conversation.objects.get(pk=payload["id"])
    assert conversation.profile_digest
    assert conversation.assistant_profile_id is not None


@pytest.mark.django_db
def test_legacy_conversation_stays_unpinned(staff_client, monkeypatch):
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
        data=json.dumps({"title": "Legacy"}),
        content_type="application/json",
    ).json()["id"]
    sent = client.post(
        reverse("aiproviders_conversation_messages", args=[conversation_id]),
        data=json.dumps({"content": "hello", "request_id": "legacy-1"}),
        content_type="application/json",
    )
    assert sent.status_code == 200
    assert "assistant_profile" not in seen
    assert "skill" not in seen
    conversation = Conversation.objects.get(pk=conversation_id)
    assert conversation.profile_slug == ""


@pytest.mark.django_db
def test_turn_pins_skill_and_replays_same_refs(staff_client, monkeypatch):
    client, _user = staff_client
    _import_builtins()
    seen = _fake_business_prompt(monkeypatch, skill_slug="contract_analysis")
    conversation_id = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"assistant_profile": "legal_assistant"}),
        content_type="application/json",
    ).json()["id"]
    url = reverse("aiproviders_conversation_messages", args=[conversation_id])
    first = client.post(
        url,
        data=json.dumps(
            {
                "content": "Analyse les clauses",
                "request_id": "turn-1",
                "skill": "contract_analysis",
                "skill_input": {
                    "document": "Contrat fictif avec clauses contradictoires.",
                    "jurisdiction": "France",
                },
            }
        ),
        content_type="application/json",
    )
    assert first.status_code == 200
    assert first.json()["skill"]["slug"] == "contract_analysis"
    assert seen["assistant_profile"] == "legal_assistant@1"
    assert seen["role"] == "lawyer@1"
    handle = Handle.objects.get(request_id="turn-1")
    assert handle.definition_refs["skill"]["slug"] == "contract_analysis"
    assert handle.steps.filter(skill_step_id="clauses").exists()
    replay = client.post(
        url,
        data=json.dumps(
            {
                "content": "Analyse les clauses",
                "request_id": "turn-1",
                "skill": "contract_analysis",
                "skill_input": {
                    "document": "Contrat fictif avec clauses contradictoires.",
                    "jurisdiction": "France",
                },
            }
        ),
        content_type="application/json",
    )
    assert replay.json()["replayed"] is True
    assert replay.json()["skill"]["version"] == 1


@pytest.mark.django_db
def test_requires_input_does_not_run_as_failure(staff_client, monkeypatch):
    client, _user = staff_client
    _import_builtins()
    _fake_business_prompt(monkeypatch, skill_slug="contract_analysis")
    conversation_id = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"assistant_profile": "legal_assistant@1"}),
        content_type="application/json",
    ).json()["id"]
    sent = client.post(
        reverse("aiproviders_conversation_messages", args=[conversation_id]),
        data=json.dumps(
            {
                "content": "Analyse",
                "request_id": "need-doc",
                "skill": "contract_analysis",
            }
        ),
        content_type="application/json",
    )
    assert sent.status_code == 200
    assert sent.json()["status"] == "requires_input"
    assert "document" in sent.json()["content"]


@pytest.mark.django_db
def test_request_id_conflict_on_different_payload(staff_client, monkeypatch):
    _client, user = staff_client
    _import_builtins()
    _fake_business_prompt(monkeypatch, skill_slug="legal_drafting", content="lettre")
    service = ConversationService()
    conversation = service.create(_scope(user), assistant_profile="legal_assistant@1")
    service.send_message(
        str(conversation.id),
        _scope(user),
        content="Prépare un courrier",
        request_id="same",
        skill="legal_drafting",
    )
    with pytest.raises(ConversationConflict):
        service.send_message(
            str(conversation.id),
            _scope(user),
            content="Autre demande",
            request_id="same",
            skill="legal_drafting",
        )


@pytest.mark.django_db
def test_two_turns_can_use_two_skills_with_same_role(staff_client, monkeypatch):
    client, _user = staff_client
    _import_builtins()
    conversation_id = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"assistant_profile": "legal_assistant@1"}),
        content_type="application/json",
    ).json()["id"]
    url = reverse("aiproviders_conversation_messages", args=[conversation_id])
    _fake_business_prompt(monkeypatch, skill_slug="contract_analysis")
    first = client.post(
        url,
        data=json.dumps(
            {
                "content": "Analyse le contrat",
                "request_id": "legal-1",
                "skill": "auto",
                "skill_input": {"document": "Obligation sans date. France."},
            }
        ),
        content_type="application/json",
    )
    _fake_business_prompt(
        monkeypatch, skill_slug="legal_drafting", content="projet de courrier"
    )
    second = client.post(
        url,
        data=json.dumps(
            {
                "content": "Prépare un projet de courrier",
                "request_id": "legal-2",
                "skill": "auto",
            }
        ),
        content_type="application/json",
    )
    assert first.json()["skill"]["slug"] == "contract_analysis"
    assert second.json()["skill"]["slug"] == "legal_drafting"
    assert first.json()["role"]["slug"] == second.json()["role"]["slug"] == "lawyer"
    conversation = Conversation.objects.get(pk=conversation_id)
    assert conversation.profile_version == 1
    assert conversation.messages.count() == 4


@pytest.mark.django_db
def test_revoked_profile_blocks_new_run(staff_client, monkeypatch):
    _client, user = staff_client
    _import_builtins()
    _fake_business_prompt(monkeypatch, skill_slug="legal_drafting", content="ok")
    service = ConversationService()
    conversation = service.create(_scope(user), assistant_profile="legal_assistant@1")
    DefinitionService().retire(
        "profile", DefinitionRef("legal_assistant", 1), namespace="builtin"
    )
    with pytest.raises(ConversationAccessError):
        service.send_message(
            str(conversation.id),
            _scope(user),
            content="encore",
            request_id="revoked",
            skill="legal_drafting",
        )


@pytest.mark.django_db
def test_other_user_cannot_see_pinned_conversation(staff_client, client, monkeypatch):
    owner_client, _owner = staff_client
    _import_builtins()
    _fake_business_prompt(monkeypatch, skill_slug="legal_drafting", content="secret")
    conversation_id = owner_client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"assistant_profile": "legal_assistant@1"}),
        content_type="application/json",
    ).json()["id"]
    other = User.objects.create_user("other", password="other", is_staff=True)
    client.force_login(other)
    detail = client.get(reverse("aiproviders_conversation", args=[conversation_id]))
    assert detail.status_code == 404


@pytest.mark.django_db
def test_profiles_catalog_hides_instructions(staff_client):
    client, _user = staff_client
    _import_builtins()
    listed = client.get(reverse("aiproviders_profiles"))
    assert listed.status_code == 200
    payload = listed.json()["profiles"]
    legal = next(item for item in payload if item["slug"] == "legal_assistant")
    assert "instructions" not in legal
    assert legal["skills"][0]["description"]
    encoded = json.dumps(payload)
    assert "Identifier la juridiction" not in encoded


@pytest.mark.django_db
def test_client_cannot_override_role_policy(staff_client):
    client, _user = staff_client
    response = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"title": "x", "routing": {"allowed_providers": ["openai"]}}),
        content_type="application/json",
    )
    assert response.status_code == 400


@pytest.mark.django_db
def test_summary_prompt_does_not_receive_role(owner_user, monkeypatch):
    _import_builtins()
    seen = {}

    def fake_prompt(instruction, **kwargs):
        seen.update(kwargs)
        return [
            {
                "name": "openai",
                "result": {
                    "result": {
                        "facts": ["fait"],
                        "open_tasks": [],
                        "preferences": [],
                    },
                    "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
                },
                "response_time": 0.1,
            }
        ]

    monkeypatch.setattr(
        "django_aiproviders.services.summarization.prompt_ai", fake_prompt
    )
    monkeypatch.setattr(
        "django_aiproviders.services.summarization._backend_supports_summary",
        lambda backend: True,
    )
    service = ConversationService()
    conversation = service.create(
        _scope(owner_user), title="Memoire", assistant_profile="legal_assistant@1"
    )
    for index in range(1, 13):
        conversation.messages.create(
            sequence=index,
            role="user" if index % 2 else "assistant",
            content=f"Fact {index} " + ("x" * 80),
        )
    conversation.version = 13
    conversation.policy = {
        **(conversation.policy or {}),
        "context_window": 900,
        "output_reserve": 40,
        "system_tokens": 16,
        "min_recent_messages": 4,
        "summary_threshold": 0.2,
    }
    conversation.save(update_fields=["version", "policy"])
    SummarizationService().compact(
        conversation, _scope(owner_user), backend="openai", force=True
    )
    assert "assistant_profile" not in seen
    assert "role" not in seen
    assert "skill" not in seen
    assert seen.get("intent") == "conversation_summary"


@pytest.fixture
def owner_user(db):
    return User.objects.create_user("owner", password="owner", is_staff=True)


@pytest.mark.django_db
def test_published_skill_v2_does_not_upgrade_pinned_profile(staff_client):
    client, _user = staff_client
    _import_builtins()
    created = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"assistant_profile": "legal_assistant@1"}),
        content_type="application/json",
    )
    skill = _load_default("skills", "contract_analysis.json")
    skill["version"] = 2
    skill["description"] = (
        "Analyser un contrat, extraire les clauses et produire une synthèse v2."
    )
    service = DefinitionService()
    service.import_bundle(
        {"schema_version": 1, "skills": [skill], "roles": [], "profiles": []},
        namespace="builtin",
        source="import",
    )
    conversation = Conversation.objects.get(pk=created.json()["id"])
    assert conversation.profile_version == 1
    assert Skill.objects.filter(slug="contract_analysis", version=2).exists()
    assert conversation.assistant_profile.version == 1
    role = _load_default("roles", "lawyer.json")
    role["version"] = 2
    role["allowed_skills"] = [
        {"slug": "contract_analysis", "version": 2},
        {"slug": "legal_drafting", "version": 1},
    ]
    profile = _load_default("profiles", "legal_assistant.json")
    profile["version"] = 2
    profile["role"] = {"slug": "lawyer", "version": 2}
    profile["skills"] = [
        {"slug": "contract_analysis", "version": 2},
        {"slug": "legal_drafting", "version": 1},
    ]
    service.import_bundle(
        {
            "schema_version": 1,
            "skills": [],
            "roles": [role],
            "profiles": [profile],
        },
        namespace="builtin",
        source="import",
    )
    upgraded = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"assistant_profile": "legal_assistant@2"}),
        content_type="application/json",
    )
    assert upgraded.status_code == 201
    assert upgraded.json()["assistant_profile"]["version"] == 2
    conversation.refresh_from_db()
    assert conversation.profile_version == 1


@pytest.mark.django_db
def test_attach_profile_on_legacy_conversation(staff_client):
    client, _user = staff_client
    _import_builtins()
    conversation_id = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"title": "Legacy"}),
        content_type="application/json",
    ).json()["id"]
    attached = client.patch(
        reverse("aiproviders_conversation", args=[conversation_id]),
        data=json.dumps({"assistant_profile": "legal_assistant"}),
        content_type="application/json",
    )
    assert attached.status_code == 200
    assert attached.json()["assistant_profile"]["slug"] == "legal_assistant"
    again = client.patch(
        reverse("aiproviders_conversation", args=[conversation_id]),
        data=json.dumps({"assistant_profile": "legal_assistant@1"}),
        content_type="application/json",
    )
    assert again.status_code == 403


@pytest.mark.django_db
def test_explicit_skill_slug_is_pinned_to_profile_version(staff_client, monkeypatch):
    client, _user = staff_client
    _import_builtins()
    seen = _fake_business_prompt(monkeypatch, skill_slug="contract_analysis")
    conversation_id = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"assistant_profile": "legal_assistant@1"}),
        content_type="application/json",
    ).json()["id"]
    sent = client.post(
        reverse("aiproviders_conversation_messages", args=[conversation_id]),
        data=json.dumps(
            {
                "content": "Analyse",
                "request_id": "pin-skill",
                "skill": "contract_analysis",
                "skill_input": {"document": "Contrat fictif."},
            }
        ),
        content_type="application/json",
    )
    assert sent.status_code == 200
    assert seen["skill"] == "contract_analysis@1"


@pytest.mark.django_db
def test_skill_none_is_forwarded(staff_client, monkeypatch):
    client, _user = staff_client
    _import_builtins()
    seen = _fake_business_prompt(monkeypatch, skill_slug="legal_drafting")
    conversation_id = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"assistant_profile": "legal_assistant@1"}),
        content_type="application/json",
    ).json()["id"]
    sent = client.post(
        reverse("aiproviders_conversation_messages", args=[conversation_id]),
        data=json.dumps(
            {
                "content": "Question generale",
                "request_id": "none-1",
                "skill": "none",
            }
        ),
        content_type="application/json",
    )
    assert sent.status_code == 200
    assert seen["skill"] == "none"


@pytest.mark.django_db
def test_profiles_catalog_requires_profile_permission(staff_client, settings):
    client, user = staff_client
    settings.AIPROVIDERS_PROFILE_PERMISSION = "django_aiproviders.use_profile"
    denied = client.get(reverse("aiproviders_profiles"))
    assert denied.status_code == 403
    user.is_superuser = True
    user.save(update_fields=["is_superuser"])
    _import_builtins()
    allowed = client.get(reverse("aiproviders_profiles"))
    assert allowed.status_code == 200


def _grant_conversation_admin(user) -> None:
    perms = Permission.objects.filter(
        content_type__app_label="django_aiproviders",
        codename__in=[
            "view_conversation",
            "change_conversation",
            "delete_conversation",
        ],
    )
    user.user_permissions.add(*perms)


@pytest.mark.django_db
def test_admin_hides_other_user_conversation(staff_client):
    owner_client, owner = staff_client
    _grant_conversation_admin(owner)
    owner = User.objects.get(pk=owner.pk)
    owner_client.force_login(owner)
    conversation_id = owner_client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"title": "Prive"}),
        content_type="application/json",
    ).json()["id"]
    other = User.objects.create_user(
        "other-admin", password="other", is_staff=True, is_superuser=False
    )
    _grant_conversation_admin(other)
    other_client = Client()
    other_client.force_login(User.objects.get(pk=other.pk))
    listed = other_client.get("/admin/django_aiproviders/conversation/")
    assert listed.status_code == 200
    assert conversation_id not in listed.content.decode("utf-8")
    detail = other_client.get(
        f"/admin/django_aiproviders/conversation/{conversation_id}/change/"
    )
    assert detail.status_code in {302, 403, 404}
    owner_view = owner_client.get(
        f"/admin/django_aiproviders/conversation/{conversation_id}/change/"
    )
    assert owner_view.status_code == 200
