import json
from importlib.resources import files

import pytest
from aiproviders.providers.openai import OpenAIProvider
from django.contrib.auth.models import User
from django.urls import reverse
from django_aiproviders.models import Conversation, Handle, HandleStep
from django_aiproviders.scope import ConversationScope
from django_aiproviders.services.conversation import ConversationService
from django_aiproviders.services.definitions import DefinitionService
from django_aiproviders.services.summarization import SummarizationService

CONTRACT = (
    "CONTRAT FICTIF FOURNISSEUR\n"
    "Article 4.2: livraison sous 15 jours.\n"
    "Article 7: livraison sous 30 jours.\n"
    "Le prestataire assure la maintenance, sans date d'effet.\n"
    "Juridiction: France.\n"
)


def _load_default(kind: str, name: str) -> dict:
    raw = (
        files("aiproviders.definitions")
        .joinpath("defaults", kind, name)
        .read_text(encoding="utf-8")
    )
    return json.loads(raw)


def _cabinet_bundle() -> dict:
    skill = _load_default("skills", "contract_analysis.json")
    drafting = _load_default("skills", "legal_drafting.json")
    role = _load_default("roles", "lawyer.json")
    profile = _load_default("profiles", "legal_assistant.json")
    skill["slug"] = "cabinet_analysis"
    drafting["slug"] = "cabinet_drafting"
    role["slug"] = "cabinet_lawyer"
    role["allowed_skills"] = [
        {"slug": "cabinet_analysis", "version": 1},
        {"slug": "cabinet_drafting", "version": 1},
    ]
    profile["slug"] = "cabinet_assistant"
    profile["role"] = {"slug": "cabinet_lawyer", "version": 1}
    profile["skills"] = [
        {"slug": "cabinet_analysis", "version": 1},
        {"slug": "cabinet_drafting", "version": 1},
    ]
    return {
        "schema_version": 1,
        "skills": [skill, drafting],
        "roles": [role],
        "profiles": [profile],
    }


def _legal_bundle(*, version: int = 1, routed: bool = True) -> dict:
    skill = _load_default("skills", "contract_analysis.json")
    drafting = _load_default("skills", "legal_drafting.json")
    role = _load_default("roles", "lawyer.json")
    profile = _load_default("profiles", "legal_assistant.json")
    skill["version"] = version
    drafting["version"] = version
    role["version"] = version
    role["allowed_skills"] = [
        {"slug": "contract_analysis", "version": version},
        {"slug": "legal_drafting", "version": version},
    ]
    profile["version"] = version
    profile["role"] = {"slug": "lawyer", "version": version}
    profile["skills"] = [
        {"slug": "contract_analysis", "version": version},
        {"slug": "legal_drafting", "version": version},
    ]
    if routed:
        profile["routing"]["allowed_providers"] = ["light-provider", "heavy-provider"]
        profile["routing"]["routes"] = {
            "skill_selector": {
                "tier": "light",
                "provider": "light-provider",
                "requires": ["structured_json"],
            },
            "extract": {"tier": "light", "provider": "light-provider"},
            "analyze": {"tier": "heavy", "provider": "heavy-provider"},
            "verify": {"tier": "balanced", "provider": "heavy-provider"},
            "summarize": {"tier": "balanced", "provider": "light-provider"},
            "generate": {"tier": "balanced", "provider": "light-provider"},
            "conversation_summary": {
                "tier": "light",
                "provider": "light-provider",
                "requires": ["structured_json"],
            },
        }
    return {
        "schema_version": 1,
        "skills": [skill, drafting],
        "roles": [role],
        "profiles": [profile],
    }


def _contract_result() -> dict:
    return {
        "result": {
            "summary": "Clauses de délai contradictoires et obligation sans date.",
            "risks": [
                {
                    "clause": "4.2/7",
                    "finding": "Délais de livraison contradictoires",
                    "uncertainty": "Date de maintenance absente",
                }
            ],
            "missing_information": ["date de maintenance"],
        }
    }


def _ready_provider(name: str, calls: list[tuple[str, str]]) -> OpenAIProvider:
    provider = OpenAIProvider()
    provider.name = name
    provider.is_config_ready = lambda: True  # type: ignore[method-assign]
    provider.are_packages_installed = lambda: True  # type: ignore[method-assign]

    def fake_run(payload):
        intent = str(payload.get("type") or "")
        calls.append((name, intent))
        usage = {"input_tokens": 3, "output_tokens": 2, "total_tokens": 5}
        if intent == "skill_selector":
            instruction = str(payload.get("instruction") or "").lower()
            slug = (
                "legal_drafting" if "courrier" in instruction else "contract_analysis"
            )
            return {
                "skill_slug": slug,
                "skill_version": 1,
                "confidence": 0.94,
                "usage": usage,
            }
        if intent == "extract":
            return {"result": {"clauses": ["4.2", "7"]}, "usage": usage}
        if intent == "analyze":
            return {"result": {"risks": ["délai contradictoire"]}, "usage": usage}
        if intent == "verify":
            return {"result": {"ok": True}, "usage": usage}
        if intent == "summarize":
            return {**_contract_result(), "usage": usage}
        if intent == "planner":
            return {
                "intent": "generate",
                "format": "text",
                "confidence": 1.0,
                "usage": usage,
            }
        if intent == "generate":
            return {
                "content": "Projet de courrier à faire valider.",
                "result": "Projet de courrier à faire valider.",
                "usage": usage,
            }
        if intent == "conversation_summary":
            return {
                "objective": "Suivre l'analyse du contrat fictif",
                "facts": ["Analyse du contrat fictif"],
                "decisions": [],
                "open_tasks": ["Valider le projet de courrier"],
                "preferences": [],
                "result": "contrat fictif",
                "usage": usage,
            }
        return {"content": "ok", "result": "ok", "usage": usage}

    provider._run_llm_provider_impl = fake_run  # type: ignore[method-assign]
    return provider


@pytest.fixture
def staff_client(client, db):
    user = User.objects.create_user("legal-staff", password="staff", is_staff=True)
    client.force_login(user)
    return client, user


def _install_providers(monkeypatch, calls: list[tuple[str, str]]):
    light = _ready_provider("light-provider", calls)
    heavy = _ready_provider("heavy-provider", calls)

    def fake_get_providers(**kwargs):
        search = kwargs.get("attribute_search") or {}
        name = search.get("name")
        providers = [light, heavy]
        if name:
            return [item for item in providers if item.name == name]
        return providers

    monkeypatch.setattr("aiproviders.fallback.get_providers", fake_get_providers)
    monkeypatch.setattr("aiproviders.helpers.get_providers", fake_get_providers)
    return light, heavy


@pytest.mark.django_db
def test_legal_assistant_demo_section_11(staff_client, monkeypatch):
    client, user = staff_client
    calls: list[tuple[str, str]] = []
    _install_providers(monkeypatch, calls)
    DefinitionService().import_bundle(_legal_bundle(), namespace="default")

    created = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps(
            {
                "title": "Contrat fournisseur",
                "assistant_profile": {"slug": "legal_assistant", "version": 1},
            }
        ),
        content_type="application/json",
    )
    assert created.status_code == 201
    conversation_id = created.json()["id"]
    url = reverse("aiproviders_conversation_messages", args=[conversation_id])

    analysis = client.post(
        url,
        data=json.dumps(
            {
                "content": "Analyse les clauses et présente les risques.",
                "request_id": "legal-analysis",
                "skill": "auto",
                "skill_input": {"document": CONTRACT, "jurisdiction": "France"},
            }
        ),
        content_type="application/json",
    )
    assert analysis.status_code == 200, analysis.json()
    payload = analysis.json()
    assert payload["status"] == "completed"
    assert payload["assistant_profile"]["slug"] == "legal_assistant"
    assert payload["role"]["slug"] == "lawyer"
    assert payload["skill"]["slug"] == "contract_analysis"
    assert payload["skill"]["version"] == 1
    handle = Handle.objects.get(request_id="legal-analysis")
    intents = list(handle.steps.values_list("intent", flat=True))
    assert "skill_selector" in intents
    assert intents[-4:] == ["extract", "analyze", "verify", "summarize"]
    providers = {step.provider for step in handle.steps.all() if step.provider}
    assert "light-provider" in providers
    assert "heavy-provider" in providers
    assert HandleStep.objects.filter(handle=handle, skill_step_id="clauses").exists()
    raw = handle.response.get("raw") if isinstance(handle.response, dict) else {}
    result = raw.get("result") if isinstance(raw, dict) else {}
    business = result.get("result") if isinstance(result, dict) else {}
    assert business["summary"]
    assert business["risks"][0]["clause"] == "4.2/7"
    encoded = json.dumps(handle.response)
    assert "OPENAI_API_KEY" not in encoded

    drafting = client.post(
        url,
        data=json.dumps(
            {
                "content": "Prépare un projet de courrier à partir de cette analyse.",
                "request_id": "legal-draft",
                "skill": "auto",
            }
        ),
        content_type="application/json",
    )
    assert drafting.status_code == 200, drafting.json()
    assert drafting.json()["skill"]["slug"] == "legal_drafting"
    assert drafting.json()["role"]["slug"] == "lawyer"
    draft_handle = Handle.objects.get(request_id="legal-draft")
    assert draft_handle.definition_refs["skill"]["slug"] == "legal_drafting"
    conversation = Conversation.objects.get(pk=conversation_id)
    assert conversation.messages.count() == 4
    assert conversation.profile_version == 1

    for index in range(5, 17):
        conversation.messages.create(
            sequence=index,
            role="user" if index % 2 else "assistant",
            content=f"Fact {index} " + ("x" * 80),
        )
    conversation.version = 17
    conversation.policy = {
        **(conversation.policy or {}),
        "context_window": 900,
        "output_reserve": 40,
        "system_tokens": 16,
        "min_recent_messages": 4,
        "summary_threshold": 0.1,
        "summarization": True,
    }
    conversation.save(update_fields=["version", "policy"])
    scope = ConversationScope(owner_id=user.id, scope="")
    summary_usage = SummarizationService().compact(
        conversation, scope, backend="light-provider", force=True
    )
    assert summary_usage is not None
    conversation.refresh_from_db()
    assert conversation.messages.count() == 16
    summary = conversation.summaries.order_by("-created_at").first()
    assert summary is not None
    assert "Identifier la juridiction" not in (summary.content or "")

    DefinitionService().import_bundle(_legal_bundle(version=2), namespace="default")
    conversation.refresh_from_db()
    assert conversation.profile_version == 1
    assert conversation.assistant_profile.version == 1
    next_thread = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"assistant_profile": "legal_assistant@2"}),
        content_type="application/json",
    )
    assert next_thread.status_code == 201
    assert next_thread.json()["assistant_profile"]["version"] == 2

    before = list(calls)
    other = User.objects.create_user("other-legal", password="other", is_staff=True)
    client.force_login(other)
    hidden = client.get(reverse("aiproviders_conversation", args=[conversation_id]))
    assert hidden.status_code == 404
    client.force_login(user)
    blocked_provider = client.post(
        url,
        data=json.dumps(
            {
                "content": "Encore",
                "request_id": "blocked-provider",
                "skill": "legal_drafting",
                "bck": "openai",
            }
        ),
        content_type="application/json",
    )
    assert blocked_provider.status_code in {403, 502}
    blocked_skill = client.post(
        url,
        data=json.dumps(
            {
                "content": "Fais un café",
                "request_id": "blocked-skill",
                "skill": "general_chat",
            }
        ),
        content_type="application/json",
    )
    assert blocked_skill.status_code in {403, 502}

    DefinitionService().import_bundle(_cabinet_bundle(), namespace="cabinet")
    foreign_profile = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"assistant_profile": "cabinet_assistant@1"}),
        content_type="application/json",
    )
    assert foreign_profile.status_code == 403

    tool_bundle = _legal_bundle(version=3)
    tool_bundle["skills"][0]["required_tools"] = ["secret_search"]
    tool_bundle["skills"][0]["optional_tools"] = []
    DefinitionService().import_bundle(tool_bundle, namespace="default")
    tool_thread = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"assistant_profile": "legal_assistant@3"}),
        content_type="application/json",
    )
    assert tool_thread.status_code == 201
    blocked_tool = client.post(
        reverse(
            "aiproviders_conversation_messages",
            args=[tool_thread.json()["id"]],
        ),
        data=json.dumps(
            {
                "content": "Analyse les clauses et présente les risques.",
                "request_id": "blocked-tool",
                "skill": "contract_analysis",
                "skill_input": {"document": CONTRACT, "jurisdiction": "France"},
            }
        ),
        content_type="application/json",
    )
    assert blocked_tool.status_code == 403
    assert calls == before


@pytest.mark.django_db
def test_pinned_conversation_keeps_v1_when_profile_v2_exists(staff_client, monkeypatch):
    client, _user = staff_client
    calls: list[tuple[str, str]] = []
    _install_providers(monkeypatch, calls)
    service = DefinitionService()
    service.import_bundle(_legal_bundle(), namespace="default")
    conversation_id = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"assistant_profile": "legal_assistant@1"}),
        content_type="application/json",
    ).json()["id"]
    service.import_bundle(_legal_bundle(version=2), namespace="default")
    conversation = Conversation.objects.get(pk=conversation_id)
    assert conversation.profile_version == 1
    created = ConversationService().create(
        ConversationScope(owner_id=_user.id, scope=""),
        assistant_profile="legal_assistant@2",
    )
    assert created.profile_version == 2
    assert created.role_version == 2
