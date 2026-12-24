# AIProviders

Monorepo contenant **aiproviders** (bibliothèque Python pour les fournisseurs IA) et **django-aiproviders** (intégration Django).

## CI

CI checks the Python 3.12 / Django 5.2 installation, package builds, Ruff,
Bandit, Python package dependency advisories, wheel installation, and the pytest
suites. The Django dependency audit is not yet available because the local
Python package is unpublished. A `v*` tag publishes both packages to PyPI;
tags containing `rc` publish to TestPyPI.

## Packages

### aiproviders — `python-aiproviders/`

Bibliothèque Python pour la gestion des fournisseurs d'IA. Interface unifiée vers plusieurs providers (OpenAI, Anthropic, Google, Mistral, Groq, Grok, DeepSeek, Bedrock, Meta, Scaleway) via ProviderKit.

- **Providers** : OpenAI, Scaleway, Anthropic, Google, Mistral, Groq, Grok, DeepSeek, AWS Bedrock, Meta et Llama local (GGUF)
- **Services** : prompt, generate, classify, run_llm_provider
- **CLI** : `aiproviders prompt --instruction "..."`, `aiproviders prompt --instruction "..." --chat`, `aiproviders models`, `aiproviders provider --list`

📁 Détails : [python-aiproviders/README.md](python-aiproviders/README.md) | Docs : [python-aiproviders/docs/](python-aiproviders/docs/)

### django-aiproviders — `django-aiproviders/`

Intégration Django pour AIProviders.

📁 Docs : [django-aiproviders/docs/](django-aiproviders/docs/)

## Structure du dépôt

```
aiproviders/
├── python-aiproviders/   # Bibliothèque core
├── django-aiproviders/   # Intégration Django
└── README.md
```

## Développement

```bash
python -m pip install -e ./python-aiproviders -e ./django-aiproviders pytest pytest-django
python -m pytest python-aiproviders/tests django-aiproviders/tests
```

Provider keys are listed in [`.env.example`](.env.example). Copy that file to
`django-aiproviders/.env` for the local Django server, or export the variables
for the Python CLI.

## Licence

MIT

## CI packaging check

CI also installs the built wheel(s) in a clean environment and checks their
dependencies, imports, and packaged JSON assets. Publication happens only from
the Release workflow.

## Local audit

Install the project's development/test dependencies (including both local
packages where applicable), plus the audit tools:

```bash
python -m pip install ruff mypy bandit pip-audit vulture radon xenon pytest pytest-django pytest-cov build twine
make audit
```

Use the activated environment's Python, or pass `make audit PYTHON=/path/to/python`.
On systems without Make, run `python scripts/audit.py` directly. Git is required;
The audit reports missing test
suites and runs all available checks even when earlier checks fail.
Xenon checks the absolute C, module B, and average A complexity thresholds. Existing
lint, typing, security, dependency, or test findings can make the audit fail.
CI also runs this audit as a separate job and reports Radon maintainability without imposing a threshold.
