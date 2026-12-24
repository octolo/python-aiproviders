import json
from importlib import import_module

import pytest
from django.contrib.auth.models import User
from django.urls import reverse
from django_aiproviders.models import Handle
from django_aiproviders.views.prompt import _extract_content_and_usage

prompt_views = import_module("django_aiproviders.views.prompt")


@pytest.fixture
def staff_client(client, db):
    user = User.objects.create_user("staff", password="staff", is_staff=True)
    client.force_login(user)
    return client


def test_prompt_views_require_staff(client):
    for name in ("aiproviders_prompt", "aiproviders_widget", "aiproviders_assistant"):
        response = client.get(reverse(name))
        assert response.status_code == 302
        assert "/admin/login/" in response["Location"]


def test_staff_can_open_prompt_pages(staff_client):
    prompt = staff_client.get(reverse("aiproviders_prompt"))
    assistant = staff_client.get(reverse("aiproviders_assistant"))
    widget = staff_client.get(reverse("aiproviders_widget"))

    assert prompt.status_code == 200
    assert b"View in JSON" in prompt.content
    assert b"hrla" not in prompt.content
    assert assistant.status_code == 200
    assert b"csrfmiddlewaretoken" in assistant.content
    assert widget.status_code == 200


def test_prompt_html_query_link_is_valid(staff_client):
    response = staff_client.get(reverse("aiproviders_prompt"), {"q": "1+1"})
    assert response.status_code == 200
    assert b'method="post"' in response.content
    assert b"1+1" in response.content
    assert b"hrla" not in response.content


def test_extract_content_keeps_usage_from_direct_payload():
    content, usage = _extract_content_and_usage(
        {
            "content": "hello",
            "usage": {"input_tokens": 2, "output_tokens": 1, "total_tokens": 3},
        }
    )
    assert content == "hello"
    assert usage["total_tokens"] == 3

    content, usage = _extract_content_and_usage(
        {
            "result": {"content": "hello", "result": "hello"},
            "usage": {"input_tokens": 4, "output_tokens": 2, "total_tokens": 6},
        }
    )
    assert content == "hello"
    assert usage["total_tokens"] == 6


def test_extract_content_reads_chat_result_and_message():
    payload = {
        "Result": {"result": "bonjour", "message": "bonjour"},
        "raw": {
            "result": {"result": "bonjour", "message": "bonjour"},
            "usage": {"input_tokens": 3, "output_tokens": 1, "total_tokens": 4},
        },
    }
    content, usage = _extract_content_and_usage(json.dumps(payload))
    assert content == "bonjour"
    assert usage["total_tokens"] == 4


def test_handle_str_uses_instruction(db):
    handle = Handle(instruction="hello world", model_name="gpt-4.1")
    assert "hello world" in str(handle)


def test_prompt_get_with_query_does_not_call_the_provider(staff_client, monkeypatch):
    called = {"value": False}

    def fake_prompt(*args, **kwargs):
        called["value"] = True
        return []

    monkeypatch.setattr(prompt_views, "prompt_ai", fake_prompt)
    response = staff_client.get(
        reverse("aiproviders_prompt"),
        {"q": "hello", "format": "json"},
    )
    assert response.status_code == 200
    assert called["value"] is False
    assert Handle.objects.count() == 0
    payload = response.json()
    assert payload["results"] == []
    assert payload.get("deprecated")


def test_prompt_post_rejects_invalid_payloads(staff_client):
    url = reverse("aiproviders_prompt")
    cases = [
        ("not-json", "application/json", 400),
        (json.dumps(["q"]), "application/json", 400),
        (json.dumps({"q": 12}), "application/json", 400),
        (json.dumps({"q": "hello", "bck": True}), "application/json", 400),
        (json.dumps({"q": "hello", "conversation": "nope"}), "application/json", 400),
        (json.dumps({"q": "x" * 9000}), "application/json", 400),
    ]
    for body, content_type, status in cases:
        response = staff_client.post(url, data=body, content_type=content_type)
        assert response.status_code == status
        payload = response.json()
        assert payload["error"]
        assert Handle.objects.count() == 0


def test_prompt_persists_handle_trace(staff_client, monkeypatch):
    class FakeProvider:
        default_model = "gpt-4.1-mini"

        def response(self, *args, **kwargs):
            return json.dumps(
                {
                    "Result": {"content": "ok"},
                    "raw": {
                        "usage": {
                            "input_tokens": 2,
                            "output_tokens": 1,
                            "total_tokens": 3,
                        }
                    },
                }
            )

    monkeypatch.setattr(
        prompt_views,
        "prompt_ai",
        lambda *args, **kwargs: [
            {
                "name": "openai",
                "provider": FakeProvider(),
                "response_time": 0.1,
            }
        ],
    )
    response = staff_client.post(
        reverse("aiproviders_prompt"),
        data=json.dumps({"q": "hello"}),
        content_type="application/json",
    )
    assert response.status_code == 200
    handle = Handle.objects.get()
    assert handle.instruction == "hello"
    assert handle.provider == "openai"
    assert handle.model_name == "gpt-4.1-mini"
    assert handle.input_tokens == 2
    assert handle.output_tokens == 1


def test_provider_admin_test_form_runs_prompt(staff_client, monkeypatch):
    captured = {}

    def fake_prompt(self, instruction, conversation=None, context=None, **kwargs):
        captured["instruction"] = instruction
        captured["model"] = kwargs.get("model")
        return {
            "result": {"content": "pong"},
            "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
        }

    monkeypatch.setattr(
        "aiproviders.providers.openai.OpenAIProvider.prompt",
        fake_prompt,
    )
    url = "/admin/django_aiproviders/aiprovidermodel/openai/model-view/"
    get_response = staff_client.get(url)
    assert get_response.status_code == 200
    post_response = staff_client.post(
        url,
        {
            "provider": "openai",
            "model_name": "gpt-4.1-mini",
            "conversation": "",
            "context": "{}",
            "instruction": "ping",
        },
    )
    assert post_response.status_code == 302
    handle = Handle.objects.get()
    assert handle.instruction == "ping"
    assert captured["instruction"] == "ping"
    assert captured["model"] == "gpt-4.1-mini"
    assert handle.model_name == "gpt-4.1-mini"
    assert (
        f"/admin/django_aiproviders/handle/{handle.pk}/change/"
        in post_response["Location"]
    )


def test_admin_pages_include_widget_assets(staff_client):
    response = staff_client.get("/admin/")
    assert response.status_code == 200
    assert b"aiproviders.js" in response.content
    assert b"tatatata" not in response.content
    login = staff_client.get("/admin/login/")
    # Authenticated staff visiting login still gets the admin chrome.
    assert login.status_code in {200, 302}
