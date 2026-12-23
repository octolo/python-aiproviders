# django-aiproviders

Django integration for [aiproviders](../python-aiproviders/README.md). Provides a virtual provider admin, optional handle traces, and a staff-only prompt widget.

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

## Endpoints

- `/aiproviders/prompt/` — staff prompt page, or JSON with `?format=json` / POST
- `/aiproviders/widget/` — widget HTML fragment
- `/aiproviders/assistant/` — staff demo page for the widget

## Configuration

Provider API keys stay in the environment (`OPENAI_API_KEY`, `SCALEWAY_API_SECRET_KEY`, …). See the core library README.

## Development

```bash
python -m pip install -e ../python-aiproviders -e . pytest pytest-django
python manage.py check
python -m pytest
```

`manage.py migrate` creates a local `admin` / `admin` superuser only when `DJANGO_AIPROVIDERS_CREATE_SUPERUSER=1`.

## License

MIT
