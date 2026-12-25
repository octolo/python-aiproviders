"""Automated Plan 3 demonstration with fake providers and synthetic data."""

from __future__ import annotations

import json
from importlib.resources import files

import pytest
from aiproviders.providers.openai import OpenAIProvider
from django.contrib import admin
from django.contrib.auth.models import Permission, User
from django.urls import reverse
from django_aiproviders.admin.handle import HandleAdmin
from django_aiproviders.models import Handle
from django_aiproviders.services.definitions import DefinitionService

CONTRACT = (
    "CONTRAT FICTIF FOURNISSEUR\n"
    "Article 4.2: livraison sous 15 jours.\n"
    "Article 7: livraison sous 30 jours.\n"
)


def _load_default(kind: str, name: str) -> dict:
    raw = (
        files("aiproviders.definitions")
        .joinpath("defaults", kind, name)
        .read_text(encoding="utf-8")
    )
    return json.loads(raw)


def _legal_bundle(*, allow_no_skill: bool = True) -> dict:
    profile = _load_default("profiles", "legal_assistant.json")
    profile["routing"]["allowed_providers"] = ["allowed"]
    profile["routing"]["max_tokens"] = 4000
    profile["selection"]["allow_no_skill"] = allow_no_skill
    return {
        "schema_version": 1,
        "skills": [
            _load_default("skills", "contract_analysis.json"),
            _load_default("skills", "legal_drafting.json"),
        ],
        "roles": [_load_default("roles", "lawyer.json")],
        "profiles": [profile],
    }


def _ready(name: str, calls: list[tuple[str, str]]) -> OpenAIProvider:
    provider = OpenAIProvider()
    provider.name = name
    provider.is_config_ready = lambda: True  # type: ignore[method-assign]
    provider.are_packages_installed = lambda: True  # type: ignore[method-assign]

    def fake_run(payload):
        intent = str(payload.get("type") or "")
        calls.append((name, intent))
        usage = {
            "input_tokens": 3,
            "output_tokens": 2,
            "total_tokens": 5,
            "total_cost": None,
        }
        if intent == "skill_selector":
            instruction = str(payload.get("instruction") or "").lower()
            if "aucun" in instruction:
                return {
                    "skill_slug": None,
                    "skill_version": None,
                    "confidence": 0.96,
                    "usage": usage,
                }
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
            return {
                "result": {
                    "summary": "Clauses contradictoires.",
                    "risks": [
                        {
                            "clause": "4.2/7",
                            "finding": "Délais contradictoires",
                            "uncertainty": "Date absente",
                        }
                    ],
                    "missing_information": ["date"],
                },
                "usage": usage,
            }
        if intent == "planner":
            return {
                "intent": "generate",
                "format": "text",
                "confidence": 1.0,
                "usage": usage,
            }
        return {
            "content": f"{name}-ok",
            "result": f"{name}-ok",
            "usage": usage,
        }

    provider._run_llm_provider_impl = fake_run  # type: ignore[method-assign]
    return provider


@pytest.fixture
def staff_client(client, db):
    user = User.objects.create_user("plan3-demo", password="staff", is_staff=True)
    client.force_login(user)
    return client, user


def _install(monkeypatch, calls):
    blocked = _ready("blocked", calls)
    allowed = _ready("allowed", calls)

    def fake_get_providers(**kwargs):
        search = kwargs.get("attribute_search") or {}
        name = search.get("name")
        providers = [blocked, allowed]
        if name:
            return [item for item in providers if item.name == name]
        return providers

    monkeypatch.setattr("aiproviders.fallback.get_providers", fake_get_providers)
    monkeypatch.setattr("aiproviders.helpers.get_providers", fake_get_providers)
    return blocked, allowed


@pytest.mark.django_db
def test_plan3_demo_section_12(staff_client, monkeypatch, settings):
    client, user = staff_client
    calls: list[tuple[str, str]] = []
    _install(monkeypatch, calls)
    DefinitionService().import_bundle(_legal_bundle(), namespace="default")

    created = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"assistant_profile": "legal_assistant@1"}),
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
                "request_id": "demo-analysis",
                "skill": "auto",
                "skill_input": {"document": CONTRACT, "jurisdiction": "France"},
            }
        ),
        content_type="application/json",
    )
    assert analysis.status_code == 200, analysis.json()
    assert analysis.json()["skill"]["slug"] == "contract_analysis"
    assert all(name != "blocked" for name, _intent in calls)

    drafting = client.post(
        url,
        data=json.dumps(
            {
                "content": "Prépare un projet de courrier.",
                "request_id": "demo-draft",
                "skill": "auto",
            }
        ),
        content_type="application/json",
    )
    assert drafting.status_code == 200, drafting.json()
    assert drafting.json()["skill"]["slug"] == "legal_drafting"
    history = client.get(url).json()["messages"]
    contents = [item["content"] for item in history]
    assert contents.count("Analyse les clauses et présente les risques.") == 1

    generic = client.post(
        url,
        data=json.dumps(
            {
                "content": "Question sans aucun skill applicable.",
                "request_id": "demo-none",
                "skill": "auto",
            }
        ),
        content_type="application/json",
    )
    assert generic.status_code == 200, generic.json()
    assert generic.json().get("skill") in (None, {})

    before = list(calls)
    blocked = client.post(
        url,
        data=json.dumps(
            {
                "content": "Encore",
                "request_id": "demo-blocked",
                "skill": "legal_drafting",
                "bck": "blocked",
            }
        ),
        content_type="application/json",
    )
    assert blocked.status_code in {403, 502}
    assert calls == before

    replay = client.post(
        url,
        data=json.dumps(
            {
                "content": "Analyse les clauses et présente les risques.",
                "request_id": "demo-analysis",
                "skill": "auto",
                "skill_input": {"document": CONTRACT, "jurisdiction": "France"},
            }
        ),
        content_type="application/json",
    )
    assert replay.status_code == 200
    assert replay.json().get("replayed") is True
    conflict = client.post(
        url,
        data=json.dumps(
            {
                "content": "Texte modifié",
                "request_id": "demo-analysis",
                "skill": "auto",
            }
        ),
        content_type="application/json",
    )
    assert conflict.status_code == 409

    settings.AIPROVIDERS_PROFILE_PERMISSION = "django_aiproviders.use_profile"
    perm = Permission.objects.get(
        content_type__app_label="django_aiproviders", codename="use_profile"
    )
    user.user_permissions.add(perm)
    user = User.objects.get(pk=user.pk)
    client.force_login(user)
    user.user_permissions.clear()
    user = User.objects.get(pk=user.pk)
    client.force_login(user)
    denied = client.post(
        url,
        data=json.dumps(
            {
                "content": "Après révocation",
                "request_id": "demo-revoked",
                "skill": "none",
            }
        ),
        content_type="application/json",
    )
    assert denied.status_code == 403

    other = User.objects.create_user("plan3-other", password="other", is_staff=True)
    client.force_login(other)
    hidden = client.get(reverse("aiproviders_conversation", args=[conversation_id]))
    assert hidden.status_code == 404

    handle = Handle.objects.get(request_id="demo-analysis")
    assert HandleAdmin(Handle, admin.site).known_cost(handle) == "unknown"
    assert handle.definition_refs["skill"]["slug"] == "contract_analysis"
    assert all(name != "blocked" for name, _intent in calls)


@pytest.mark.django_db
def test_plan3_demo_required_skill_does_not_generate(staff_client, monkeypatch):
    client, _user = staff_client
    calls: list[tuple[str, str]] = []
    _install(monkeypatch, calls)
    bundle = _legal_bundle(allow_no_skill=False)
    bundle["profiles"][0]["slug"] = "legal_required"
    DefinitionService().import_bundle(bundle, namespace="default")
    created = client.post(
        reverse("aiproviders_conversations"),
        data=json.dumps({"assistant_profile": "legal_required@1"}),
        content_type="application/json",
    )
    assert created.status_code == 201
    url = reverse("aiproviders_conversation_messages", args=[created.json()["id"]])
    response = client.post(
        url,
        data=json.dumps(
            {
                "content": "Question sans aucun skill applicable.",
                "request_id": "demo-required",
                "skill": "auto",
            }
        ),
        content_type="application/json",
    )
    assert response.status_code == 200, response.json()
    assert response.json()["status"] == "requires_skill_selection"
    assert all(intent != "generate" for _name, intent in calls)
    assert all(name != "blocked" for name, _intent in calls)
