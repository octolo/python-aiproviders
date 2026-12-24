import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

LATEST = ("django_aiproviders", "0003_handlestep")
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
