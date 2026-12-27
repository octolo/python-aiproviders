# AIProviders

Monorepo for **aiproviders**, a Python library for AI providers, and
**django-aiproviders**, its Django integration.

## CI

CI checks Python 3.10 / Django 4.2 and Python 3.12 / Django 5.2, 6.0, and 6.1, package
builds, Ruff, Bandit, dependency advisories, wheel installation, and the
pytest suites. A blocking full audit and a PostgreSQL concurrency job also
run. Django dependency audit builds the local wheels from the same commit.
A `v*` tag publishes both packages to PyPI; tags containing `rc` publish to
TestPyPI.

## Packages

### aiproviders — `python-aiproviders/`

Python library for AI provider management. Unified interface to OpenAI,
Anthropic, Google, Mistral, Groq, Grok, DeepSeek, Bedrock, Meta, Scaleway,
and local Llama models through ProviderKit.

- **Providers**: OpenAI, Scaleway, Anthropic, Google, Mistral, Groq, Grok, DeepSeek, AWS Bedrock, Meta, and local Llama (GGUF)
- **Services**: prompt, generate, classify, run_llm_provider
- **CLI**: `aiproviders prompt --instruction "..."`, `aiproviders prompt --instruction "..." --chat`, `aiproviders models`, `aiproviders provider --list`

Details: [python-aiproviders/README.md](python-aiproviders/README.md)  
Docs: [python-aiproviders/docs/](python-aiproviders/docs/)

### django-aiproviders — `django-aiproviders/`

Django integration for AIProviders.

Docs: [django-aiproviders/docs/](django-aiproviders/docs/)

## Repository structure

```
aiproviders/
├── python-aiproviders/   # Core library
├── django-aiproviders/   # Django integration
└── README.md
```

## Development

```bash
python -m pip install -e ./python-aiproviders -e ./django-aiproviders pytest pytest-django
python -m pytest python-aiproviders/tests django-aiproviders/tests
```

Provider keys are listed in [`.env.example`](.env.example). Copy that file to
`django-aiproviders/.env` for the local Django server, or export the variables
for the Python CLI.

PostgreSQL concurrency tests run when `AIPROVIDERS_TEST_POSTGRES=1` is set.
SQLite remains the default test database and cannot prove `select_for_update`
isolation.

## License

MIT

## CI packaging check

CI also installs the built wheels in a clean environment and checks their
dependencies, imports, and packaged JSON assets. Publication happens only from
the Release workflow.

## Local audit

Install the project's development and test dependencies, including both local
packages, plus the audit tools:

```bash
python -m pip install ruff mypy bandit pip-audit vulture radon xenon pytest pytest-django pytest-cov build twine
make audit
```

Use the activated environment's Python, or pass `make audit PYTHON=/path/to/python`.
On systems without Make, run `python scripts/audit.py` directly. Git is required.
The audit reports missing test suites and runs all available checks even when
earlier checks fail. Xenon checks the absolute C, module B, and average A
complexity thresholds. Existing lint, typing, security, dependency, or test
findings make the audit fail. CI runs this audit as a blocking job and reports
Radon maintainability without imposing a threshold.
