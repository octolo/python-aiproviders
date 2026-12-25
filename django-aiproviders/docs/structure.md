## Project Structure

```
django-aiproviders/
├── src/django_aiproviders/
│   ├── admin/             # Provider, Handle, Role, Skill, Profile admin
│   ├── models/            # AIProviderModel, Handle, conversations, definitions
│   ├── registry.py        # DjangoRegistry
│   ├── services/          # conversation, summarization, definitions
│   ├── management/commands/  # import/export definitions, retention
│   ├── views/             # prompt, widget, assistant, conversations
│   ├── templates/         # prompt page, widget, admin extrahead
│   ├── static/            # widget JS/CSS
│   └── urls.py
├── tests/
├── docs/
├── manage.py
└── pyproject.toml
```
