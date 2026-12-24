## Project Structure

```
django-aiproviders/
├── src/django_aiproviders/
│   ├── admin/             # Provider, Handle, Role, Skill, Profile admin
│   ├── models/            # AIProviderModel, Handle, definitions
│   ├── registry.py        # DjangoRegistry
│   ├── services/          # conversation, summarization, definitions
│   ├── management/commands/  # import/export definitions, retention
│   ├── views/             # prompt, widget, assistant
│   ├── templates/         # prompt page, widget, admin extrahead
│   ├── static/            # widget JS/CSS
│   └── urls.py
├── tests/
├── docs/
├── manage.py
└── pyproject.toml
```
