"""Concurrent conversation turns on a locking database."""

from __future__ import annotations

import json
import os
import threading
from importlib.resources import files

import pytest
from django.contrib.auth.models import User
from django.db import connection, connections
from django_aiproviders.memory import DjangoMemoryStore
from django_aiproviders.models import Conversation, ConversationSummary, Handle, Message
from django_aiproviders.scope import ConversationScope
from django_aiproviders.services.conversation import (
    ConversationConflict,
    ConversationService,
)
from django_aiproviders.services.definitions import DefinitionService


def _require_postgresql() -> None:
    if connection.vendor == "postgresql":
        return
    if os.getenv("AIPROVIDERS_TEST_POSTGRES") == "1":
        pytest.fail(
            "AIPROVIDERS_TEST_POSTGRES=1 but the test database is not PostgreSQL"
        )
    pytest.skip("PostgreSQL is required to prove select_for_update")


def _scope(user) -> ConversationScope:
    return ConversationScope(owner_id=user.id, scope="")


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


def _general_bundle() -> dict:
    return {
        "schema_version": 1,
        "skills": [_load_default("skills", "general_chat.json")],
        "roles": [_load_default("roles", "assistant.json")],
        "profiles": [_load_default("profiles", "general_assistant.json")],
    }


@pytest.fixture
def owner(db):
    _require_postgresql()
    return User.objects.create_user("pg-owner", password="owner", is_staff=True)


def _gated_prompt(
    calls: list[str],
    lock: threading.Lock,
    started: threading.Event,
    release: threading.Event,
):
    def fake_prompt(instruction, *args, **kwargs):
        skill = str(kwargs.get("skill") or "none")
        with lock:
            calls.append(skill)
        started.set()
        if not release.wait(timeout=5):
            raise TimeoutError("concurrent turn was not released")
        return [
            {
                "name": "light-provider",
                "result": {
                    "result": {"content": f"ok:{skill}"},
                    "assistant_profile": kwargs.get("assistant_profile"),
                    "role": kwargs.get("role"),
                    "skill": (
                        {"slug": skill.split("@")[0], "version": 1}
                        if skill not in {"", "none", "auto"}
                        else None
                    ),
                    "status": "completed",
                },
                "response_time": 0.0,
            }
        ]

    return fake_prompt


def _run_in_thread(target, results: list, errors: list) -> threading.Thread:
    def wrapped() -> None:
        try:
            results.append(target())
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            connections.close_all()

    thread = threading.Thread(target=wrapped)
    thread.start()
    return thread


@pytest.mark.django_db(transaction=True)
def test_concurrent_same_request_id_runs_once(owner, monkeypatch):
    calls: list[str] = []
    lock = threading.Lock()
    started = threading.Event()
    release = threading.Event()
    monkeypatch.setattr(
        "django_aiproviders.services.conversation.prompt_ai",
        _gated_prompt(calls, lock, started, release),
    )
    service = ConversationService()
    conversation = service.create(_scope(owner), title="Idempotent")
    results: list[dict] = []
    errors: list[Exception] = []

    def send():
        return ConversationService().send_message(
            str(conversation.id),
            _scope(owner),
            content="hello",
            request_id="same-turn",
        )

    first = _run_in_thread(send, results, errors)
    assert started.wait(timeout=5)
    second = _run_in_thread(send, results, errors)
    second.join(timeout=5)
    release.set()
    first.join(timeout=5)

    completed = [item for item in results if item.get("status") == "completed"]
    conflicts = [item for item in errors if isinstance(item, ConversationConflict)]
    replays = [item for item in results if item.get("replayed")]
    assert len(calls) == 1
    assert Message.objects.filter(conversation=conversation).count() == 2
    assert Handle.objects.filter(conversation_ref=conversation).count() == 1
    assert completed or replays
    assert len(completed) + len(replays) + len(conflicts) == 2
    replay = ConversationService().send_message(
        str(conversation.id),
        _scope(owner),
        content="hello",
        request_id="same-turn",
    )
    assert replay["replayed"] is True
    assert len(calls) == 1
    assert Message.objects.filter(conversation=conversation).count() == 2


@pytest.mark.django_db(transaction=True)
def test_concurrent_runs_keep_profile_and_skill_isolated(owner, monkeypatch):
    calls: list[str] = []
    lock = threading.Lock()
    entered = threading.Barrier(2)

    def fake_prompt(instruction, *args, **kwargs):
        skill = str(kwargs.get("skill") or "none")
        with lock:
            calls.append(skill)
        entered.wait(timeout=5)
        return [
            {
                "name": "light-provider",
                "result": {
                    "result": {"content": f"ok:{skill}"},
                    "assistant_profile": kwargs.get("assistant_profile"),
                    "role": kwargs.get("role"),
                    "skill": {"slug": skill.split("@")[0], "version": 1},
                    "status": "completed",
                },
                "response_time": 0.0,
            }
        ]

    monkeypatch.setattr(
        "django_aiproviders.services.conversation.prompt_ai",
        fake_prompt,
    )
    service = DefinitionService()
    service.import_bundle(_legal_bundle(), namespace="default")
    service.import_bundle(_general_bundle(), namespace="default")
    conversations = ConversationService()
    legal = conversations.create(
        _scope(owner),
        title="Legal",
        assistant_profile="legal_assistant@1",
    )
    general = conversations.create(
        _scope(owner),
        title="General",
        assistant_profile="general_assistant@1",
    )
    results: list[dict] = []
    errors: list[Exception] = []

    def send_legal():
        return ConversationService().send_message(
            str(legal.id),
            _scope(owner),
            content="Analyse",
            request_id="legal-concurrent",
            skill="contract_analysis@1",
            skill_input={"document": "Contrat fictif", "jurisdiction": "France"},
        )

    def send_general():
        return ConversationService().send_message(
            str(general.id),
            _scope(owner),
            content="Bonjour",
            request_id="general-concurrent",
            skill="general_chat@1",
        )

    first = _run_in_thread(send_legal, results, errors)
    second = _run_in_thread(send_general, results, errors)
    first.join()
    second.join()

    assert errors == []
    assert len(results) == 2
    legal.refresh_from_db()
    general.refresh_from_db()
    assert legal.profile_slug == "legal_assistant"
    assert general.profile_slug == "general_assistant"
    legal_handle = Handle.objects.get(request_id="legal-concurrent")
    general_handle = Handle.objects.get(request_id="general-concurrent")
    assert legal_handle.definition_refs["skill"]["slug"] == "contract_analysis"
    assert general_handle.definition_refs["skill"]["slug"] == "general_chat"
    assert legal_handle.conversation_ref_id == legal.id
    assert general_handle.conversation_ref_id == general.id
    assert Message.objects.filter(conversation=legal).count() == 2
    assert Message.objects.filter(conversation=general).count() == 2
    assert set(calls) == {"contract_analysis@1", "general_chat@1"}


@pytest.mark.django_db(transaction=True)
def test_concurrent_different_request_ids_keep_one_owner(owner, monkeypatch):
    calls: list[str] = []
    lock = threading.Lock()
    started = threading.Event()
    release = threading.Event()
    monkeypatch.setattr(
        "django_aiproviders.services.conversation.prompt_ai",
        _gated_prompt(calls, lock, started, release),
    )
    conversation = ConversationService().create(_scope(owner), title="Busy")
    results: list[dict] = []
    errors: list[Exception] = []

    def send(request_id: str, content: str):
        return ConversationService().send_message(
            str(conversation.id),
            _scope(owner),
            content=content,
            request_id=request_id,
        )

    first = _run_in_thread(lambda: send("turn-a", "A"), results, errors)
    assert started.wait(timeout=5)
    second = _run_in_thread(lambda: send("turn-b", "B"), results, errors)
    second.join(timeout=5)
    release.set()
    first.join(timeout=5)
    completed = [item for item in results if item.get("status") == "completed"]
    conflicts = [item for item in errors if isinstance(item, ConversationConflict)]
    assert len(calls) == 1
    assert len(completed) == 1
    assert len(conflicts) == 1
    assert Handle.objects.filter(conversation_ref=conversation).count() == 1
    assert Message.objects.filter(conversation=conversation).count() == 2


@pytest.mark.django_db(transaction=True)
def test_postgres_stale_worker_cannot_unlock_a_newer_run(owner):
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


@pytest.mark.django_db(transaction=True)
def test_postgres_stale_summary_is_rejected_after_hide(owner):
    conversation = ConversationService().create(_scope(owner), title="Sum")
    Message.objects.create(
        conversation=conversation, sequence=1, role="user", content="secret"
    )
    conversation.version = 1
    conversation.save(update_fields=["version"])
    store = DjangoMemoryStore()
    store.save_summary(
        {
            "conversation_id": str(conversation.id),
            "covered_from_seq": 1,
            "covered_through_seq": 1,
            "content": "Objective: secret",
            "expected_covered_through": None,
        },
        expected_version=1,
        scope=_scope(owner),
    )
    ConversationService().hide_message(str(conversation.id), 1, _scope(owner))
    with pytest.raises(ValueError, match="stale"):
        store.save_summary(
            {
                "conversation_id": str(conversation.id),
                "covered_from_seq": 1,
                "covered_through_seq": 1,
                "content": "Objective: rewritten",
                "expected_covered_through": 1,
            },
            expected_version=1,
            scope=_scope(owner),
        )
    latest = (
        ConversationSummary.objects.filter(conversation=conversation)
        .order_by("-created_at")
        .first()
    )
    assert latest is not None
    assert latest.status != "complete" or "rewritten" not in (latest.content or "")
