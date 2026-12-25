import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

LATEST = ("django_aiproviders", "0005_handle_request_fingerprint")
PROFILE = ("django_aiproviders", "0004_conversation_profile_digest_and_more")
HANDLESTEP = ("django_aiproviders", "0003_handlestep")
CONVERSATIONS = (
    "django_aiproviders",
    "0002_handle_error_handle_request_id_handle_run_id_and_more",
)
INITIAL = ("django_aiproviders", "0001_initial")


@pytest.mark.django_db(transaction=True)
def test_0002_preserves_existing_handle_and_can_roll_back():
    executor = MigrationExecutor(connection)
    try:
        executor.migrate([INITIAL])
        old_apps = executor.loader.project_state([INITIAL]).apps
        old_handle = old_apps.get_model("django_aiproviders", "Handle")
        old_handle.objects.create(
            instruction="legacy prompt",
            conversation="",
            context={},
            provider="openai",
            model_name="gpt-4.1",
            response={"content": "legacy"},
        )

        executor.loader.build_graph()
        executor.migrate([LATEST])
        new_apps = executor.loader.project_state([LATEST]).apps
        handle_model = new_apps.get_model("django_aiproviders", "Handle")
        handle = handle_model.objects.get(instruction="legacy prompt")
        assert handle.response == {"content": "legacy"}
        assert handle.status == "completed"
        assert handle.request_id == ""
        conversation = new_apps.get_model("django_aiproviders", "Conversation")
        assert conversation.objects.count() == 0
        step_model = new_apps.get_model("django_aiproviders", "HandleStep")
        assert step_model.objects.count() == 0

        executor.loader.build_graph()
        executor.migrate([CONVERSATIONS])
        mid_apps = executor.loader.project_state([CONVERSATIONS]).apps
        mid_handle = mid_apps.get_model("django_aiproviders", "Handle")
        assert mid_handle.objects.filter(instruction="legacy prompt").exists()
        assert ("django_aiproviders", "handlestep") not in mid_apps.all_models[
            "django_aiproviders"
        ]

        executor.loader.build_graph()
        executor.migrate([INITIAL])
        rolled = executor.loader.project_state([INITIAL]).apps
        rolled_handle = rolled.get_model("django_aiproviders", "Handle")
        assert rolled_handle.objects.filter(instruction="legacy prompt").exists()
    finally:
        executor.loader.build_graph()
        executor.migrate([LATEST])


@pytest.mark.django_db(transaction=True)
def test_0004_preserves_existing_conversations_and_handles():
    executor = MigrationExecutor(connection)
    try:
        executor.migrate([HANDLESTEP])
        old_apps = executor.loader.project_state([HANDLESTEP]).apps
        conversation_model = old_apps.get_model("django_aiproviders", "Conversation")
        handle_model = old_apps.get_model("django_aiproviders", "Handle")
        conversation = conversation_model.objects.create(title="Legacy 0.5")
        handle_model.objects.create(
            instruction="legacy turn",
            conversation="",
            context={},
            provider="openai",
            model_name="gpt-4.1",
            response={"content": "legacy"},
            conversation_ref=conversation,
            status="completed",
        )

        executor.loader.build_graph()
        executor.migrate([LATEST])
        new_apps = executor.loader.project_state([LATEST]).apps
        migrated_conversation = new_apps.get_model(
            "django_aiproviders", "Conversation"
        ).objects.get(title="Legacy 0.5")
        migrated_handle = new_apps.get_model(
            "django_aiproviders", "Handle"
        ).objects.get(instruction="legacy turn")
        assert migrated_conversation.profile_slug == ""
        assert migrated_conversation.assistant_profile_id is None
        assert migrated_handle.definition_refs == {}
        assert migrated_handle.skill_id is None
        assert migrated_handle.status == "completed"
        assert migrated_handle.request_fingerprint == ""
        assert new_apps.get_model("django_aiproviders", "Role").objects.count() == 0
        assert new_apps.get_model("django_aiproviders", "Skill").objects.count() == 0
    finally:
        executor.loader.build_graph()
        executor.migrate([LATEST])


@pytest.mark.django_db(transaction=True)
def test_0005_adds_fingerprint_without_rewriting_legacy_handles():
    executor = MigrationExecutor(connection)
    try:
        executor.migrate([PROFILE])
        old_apps = executor.loader.project_state([PROFILE]).apps
        handle_model = old_apps.get_model("django_aiproviders", "Handle")
        handle_model.objects.create(
            instruction="legacy 0004",
            conversation="",
            context={},
            provider="openai",
            model_name="gpt-4.1",
            response={"content": "legacy"},
            status="completed",
        )
        executor.loader.build_graph()
        executor.migrate([LATEST])
        migrated = (
            executor.loader.project_state([LATEST])
            .apps.get_model("django_aiproviders", "Handle")
            .objects.get(instruction="legacy 0004")
        )
        assert migrated.request_fingerprint == ""
        assert migrated.status == "completed"
    finally:
        executor.loader.build_graph()
        executor.migrate([LATEST])
