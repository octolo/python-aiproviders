# django-aiproviders

Django integration for [aiproviders](../python-aiproviders/README.md). It provides a virtual provider admin, Handle traces, staff conversations, and a prompt widget.

## Installation

```bash
pip install django-aiproviders
```

Add the app and URLs:

```python
INSTALLED_APPS = [
    # ...
    "django_boosted",
    "django_aiproviders",
]

urlpatterns = [
    path("admin/", admin.site.urls),
    path("aiproviders/", include("django_aiproviders.urls")),
]
```

The widget is injected on admin pages through `templates/admin/base_site.html`. Prompt, widget, and assistant views require a staff session.

`GET /aiproviders/prompt/` only displays the form. Running a prompt requires `POST` with CSRF. See the core notes in [python-aiproviders/docs/COMPAT_0.2.x.md](../python-aiproviders/docs/COMPAT_0.2.x.md).

## Endpoints

- `/aiproviders/prompt/` — staff prompt page on GET; a prompt run requires POST with CSRF. Kept for transition; JSON responses include a deprecation notice.
- `/aiproviders/widget/` — widget HTML fragment
- `/aiproviders/assistant/` — staff demo page for the widget
- `/aiproviders/conversations/` — create or list the current user's conversations
- `/aiproviders/conversations/<id>/messages/` — load paginated history or send a new turn
- `/aiproviders/conversations/<id>/export/` — export the owner conversation
- `/aiproviders/runs/<run_id>/` — run status and usage
- `/aiproviders/profiles/` — public catalog of published profiles

The widget stores only an opaque `conversation_id` in `sessionStorage` and reloads messages from the server. See [python-aiproviders/docs/CONVERSATIONS.md](../python-aiproviders/docs/CONVERSATIONS.md).

```bash
python manage.py summarize_conversations
```

This compact command writes a versioned summary and keeps every original message.

Roles, skills, and assistant profiles use the same JSON contracts as the Python
package. Apply `0004_conversation_profile_digest_and_more` and
`0005_handle_request_fingerprint` before using pinned conversations and
full-payload replay. Then:

```bash
python manage.py import_ai_definitions --builtin --dry-run
python manage.py import_ai_definitions --file ./assistant_bundle.json
python manage.py export_ai_definitions --output ./assistant_bundle.json
```

`DjangoRegistry` reads published revisions for `Agent`. Admin access requires
`view_definition`, `change_definition`, or `publish_definition`.

Create a conversation with a pinned profile, then send a turn:

```http
POST /aiproviders/conversations/
{"assistant_profile": "legal_assistant"}

POST /aiproviders/conversations/<id>/messages/
{"content": "Analyze the clauses", "request_id": "t1", "skill": "auto", "skill_input": {"document": "..."}}
```

`GET /aiproviders/profiles/` lists the public catalog. Conversations without a
profile keep the legacy turn loop. Conversation writes require CSRF. A forbidden
backend or skill returns HTTP 403 without calling the transport.

## Configuration

Provider API keys stay in the environment (`OPENAI_API_KEY`, `SCALEWAY_API_SECRET_KEY`, …). Copy [`../.env.example`](../.env.example) to `django-aiproviders/.env` for the local server. `manage.py` loads that file, or `ENVFILE_PATH` when set. See the core library README.

## Development

```bash
python -m pip install -e ../python-aiproviders -e . pytest pytest-django
python manage.py check
python -m pytest
```

`manage.py migrate` creates a local `admin` / `admin` superuser when none exists.

## License

MIT
