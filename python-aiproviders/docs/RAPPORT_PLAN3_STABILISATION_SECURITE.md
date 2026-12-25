# Rapport de clôture — Plan 3 stabilisation, sécurité et préparation production

Date locale des vérifications : 25 décembre 2026.

## 1. Commits et fichiers

- Commit de départ : `892de24f7e35f9bad26fa44168f2f81b339024e5` (`main`, version `0.5.0`).
- Commit final : aucun. Le working tree n'a pas été commité, poussé, tagué ni publié. La version reste `0.5.0`.
- Aucune clé API, aucune donnée réelle, aucun appel LLM facturé.

Fichiers modifiés :

- `.github/workflows/ci.yml`
- `scripts/audit.py`
- `python-aiproviders/src/aiproviders/agent.py`
- `python-aiproviders/src/aiproviders/contracts.py`
- `python-aiproviders/src/aiproviders/definitions/validation.py`
- `python-aiproviders/src/aiproviders/exceptions.py`
- `python-aiproviders/src/aiproviders/fallback.py`
- `python-aiproviders/src/aiproviders/providers/__init__.py`
- `python-aiproviders/src/aiproviders/providers/chat.py`
- `python-aiproviders/src/aiproviders/routing.py`
- `django-aiproviders/src/django_aiproviders/admin/handle.py`
- `django-aiproviders/src/django_aiproviders/models/handle.py`
- `django-aiproviders/src/django_aiproviders/services/assistants.py`
- `django-aiproviders/src/django_aiproviders/services/conversation.py`
- `django-aiproviders/src/django_aiproviders/services/summarization.py`
- `django-aiproviders/src/django_aiproviders/views/conversations.py`
- `django-aiproviders/tests/settings.py`
- `django-aiproviders/tests/test_concurrency.py`
- `django-aiproviders/tests/test_migrations.py`
- `python-aiproviders/docs/STABILIZATION.md`
- `python-aiproviders/docs/COMPAT_0.6.0.md`
- `python-aiproviders/docs/CONVERSATIONS.md`
- `python-aiproviders/README.md`

Fichiers ajoutés :

- `python-aiproviders/src/aiproviders/policy.py`
- `python-aiproviders/tests/test_plan3_security.py`
- `django-aiproviders/src/django_aiproviders/migrations/0005_handle_request_fingerprint.py`
- `django-aiproviders/tests/test_plan3_security.py`
- `django-aiproviders/tests/test_plan3_demo.py`
- `python-aiproviders/docs/PLAN_STABILISATION_SECURITE_AIPROVIDERS.md`
- `python-aiproviders/docs/RAPPORT_PLAN3_STABILISATION_SECURITE.md`

## 2. Constats SEC / SKL / MEM / CONV / CI et FIX-01 à FIX-10

| ID | Statut | Preuve |
|---|---|---|
| SEC-01 | Reproduit sur HEAD, corrigé | Le sélecteur ne transmet plus au provider interdit. Tests R01, R02, R03, R04, R05. |
| SEC-02 | Reproduit sur HEAD, corrigé | Un budget de run ne relève plus le plafond. Tests R11, R12. |
| SEC-03 | Confirmé par test Django, corrigé | POST suivant après révocation : HTTP 403, aucun nouvel appel. Tests R25, R38. |
| SEC-04 | Corrigé, avec limites documentées | Capacités, fallback, outils, traces, isolation. Tests R06–R10, R26–R31. Catalogue live non vérifié. |
| SKL-01 | Reproduit sur HEAD, corrigé | `allow_no_skill=false` + intent forcé : `requires_skill_selection`. Tests R19, démo Django. |
| SKL-02 | Reproduit sur HEAD, corrigé | Skill `instructions` conserve le format texte. Tests R21, R20, R22. |
| SKL-03 | Reproduit sur HEAD, corrigé | `null`/`null` est une réponse selector exploitable. Tests R23, R24. |
| MEM-01 | Confirmé par test, corrigé | Snapshot `[]` distinct de `None`. Tests R32, R33. |
| MEM-02 | Corrigé localement | Fenêtre modèle, budget summary, usage persisté. Tests R34–R36. |
| CONV-01 | Corrigé | Empreinte complète + HTTP 409. Tests R37, R38, migration 0005. |
| CONV-02 | Corrigé localement | Échec de finalisation testé. Concurrence PostgreSQL : 5 tests réussis, 0 skip. CI distante encore non rejouée. |
| CI-01 | Corrigé localement, CI distante non rejouée | `make audit` local exit 0. Concurrence PostgreSQL locale : 5 passed. Job GitHub non exécuté. |
| FIX-01 | Conservé et étendu | Allowlists avant selector, compare, summary. |
| FIX-02 | Conservé | Intent historique + R19/R21. |
| FIX-03 | Conservé et durci | Minimum strict, réserve avant envoi. |
| FIX-04 | Conservé et durci | Empreinte, replay, quota, finalisation en échec. |
| FIX-05 | Conservé | Verrous summary + 5 tests PostgreSQL réussis localement. |
| FIX-06 | Conservé | Trace du modèle réellement utilisé. |
| FIX-07 | Conservé et durci | Seuil, JSON, fenêtre, budget summary. |
| FIX-08 | Conservé, limite d'effet externe inchangée | Allowlist vide, pas de retry non idempotent. |
| FIX-09 | Conservé | jsonschema + selector conscient du contrat. |
| FIX-10 | Corrigé localement | Audit bloquant, typing settings, wheels. CI GitHub non relancée. |

## 3. Régressions R01–R44

Les cinq bugs HEAD (R01/R02, R11, R19, R21, R23) ont d'abord été reproduits, puis couverts par des tests qui échouaient pour la bonne raison.

| ID | Résultat local | Test / assertion |
|---|---|---|
| R01 | Passé | `test_r01_explicit_router_never_calls_blocked_provider_for_selector` : aucun transport `blocked`. |
| R02 | Passé | `test_r02_inherited_runner_uses_effective_profile_policy`. |
| R03 | Passé | `test_r03_compare_never_calls_a_provider_outside_the_allowlist`. |
| R04 | Passé | `test_r04_empty_intersection_calls_nobody`. |
| R05 | Passé | `test_r05_direct_provider_outside_policy_sends_nothing`. |
| R06 | Passé | `test_r06_client_cannot_widen_allowed_providers`. |
| R07 | Passé | `test_r07_json_request_on_text_only_model_is_refused_before_transport`. |
| R08 | Passé | `test_r08_forced_model_cannot_override_a_required_route`. |
| R09 | Passé | `test_r09_fallback_skips_a_forbidden_provider_after_a_key_failure`. |
| R10 | Passé | `test_r10_shared_provider_keeps_run_budgets_isolated`. |
| R11 | Passé | `test_r11_run_budget_cannot_raise_policy_ceiling` : plafond effectif 10. |
| R12 | Passé | zéro bloque ; valeur invalide rejetée. |
| R13 | Passé | prompt rendu trop grand bloqué avant transport. |
| R14 | Passé | coût suivant trop élevé et prix inconnu refusés. |
| R15 | Passé | `test_invalid_json_still_records_usage` : usage conservé après JSON invalide. |
| R16 | Passé | deadline expirée avant selector : pas d'appel, statut non completed. |
| R17 | Passé | `test_chat_completion_forwards_max_output_tokens`. |
| R18 | Passé | comparaison sous budget global unique. |
| R19 | Passé | skill obligatoire même avec intent forcé. |
| R20 | Passé | workflow refuse un format forcé incompatible. |
| R21 | Passé | `legal_drafting` reste en texte. |
| R22 | Passé | `input_schema` requis sans donnée : pas d'exécution. |
| R23 | Passé | vrai `run_llm_provider()` accepte `null`/`null`. |
| R24 | Passé | slug inconnu ou couple slug/version incomplet rejeté. |
| R25 | Passé | révocation : HTTP 403 avant summary/LLM. |
| R26 | Passé | autre utilisateur : catalogue/traces inaccessibles. |
| R27 | Passé | shadow local ne change pas le profil épinglé. |
| R28 | Passé | définition retirée invisible malgré cache chaud. |
| R29 | Passé | tool interdit / allowlist vide jamais appelé. |
| R30 | Passé | timeout non idempotent non relancé. |
| R31 | Passé | sentinelle absente du Handle et de la réponse HTTP. |
| R32 | Passé | premier tour : historique vide, instruction unique. |
| R33 | Passé | hide refusé pendant un run ; snapshot vide respecté. |
| R34 | Passé | fenêtre modèle plafonne le contexte configuré. |
| R35 | Passé | summary refusée pour backend interdit. |
| R36 | Passé | usage summary persisté ; admin affiche `unknown`. |
| R37 | Passé | même `request_id` avec backend/contexte différent : 409. |
| R38 | Passé | replay identique sans quota ; droits actuels exigés. |
| R39 | Passé localement | `test_concurrent_same_request_id_runs_once`, `test_concurrent_different_request_ids_keep_one_owner` : 5 passed, 0 skipped. |
| R40 | Passé localement | `test_postgres_stale_worker_cannot_unlock_a_newer_run` et `test_finalize_failure_marks_the_run_failed_and_unlocks`. |
| R41 | Passé localement | `test_postgres_stale_summary_is_rejected_after_hide`. |
| R42 | Passé localement | `python scripts/audit.py` exit 0, wheels 0.5.0 auditées. |
| R43 | Partiel | Preuve PostgreSQL locale verte. Job CI ajouté, dépôt non poussé, run GitHub absent. |
| R44 | Passé localement | migrations 0001→0005, APIs historiques, wheels hors checkout. |

Limites d'assertion : un faux provider ne prouve pas un fournisseur live. Les tests selector/format passent par le parsing réel et le contrôle d'usage.

## 4. Commandes et résultats

Environnement principal : Python 3.12.16, Django 5.2.20, SQLite. Interpréteur `/tmp/aiproviders-stab/bin/python`.

```bash
python -m pytest python-aiproviders/tests
# 199 passed

python -m pytest django-aiproviders/tests
# 98 passed, 5 skipped
# skipped : tests/test_concurrency.py, PostgreSQL requis

python manage.py check
# System check identified no issues

python -m ruff check .
python -m ruff format --check .
# All checks passed ; 126 files already formatted après le dernier format de démo

python -m mypy --config-file python-aiproviders/mypy.ini python-aiproviders/src
# Success: no issues found in 49 source files

DJANGO_SETTINGS_MODULE=tests.settings PYTHONPATH=django-aiproviders/src:django-aiproviders \
  python -m mypy --config-file django-aiproviders/mypy.ini \
  django-aiproviders/src django-aiproviders/tests/settings.py
# Success: no issues found in 45 source files

python -m xenon python-aiproviders/src --exclude '*/migrations/*' --max-absolute C --max-modules B --max-average A
python -m xenon django-aiproviders/src --exclude '*/migrations/*' --max-absolute C --max-modules B --max-average A
# exit 0

python scripts/audit.py
# All executed checks passed
# Python coverage branches 80% ; Django 75%
# pip-audit Python : No known vulnerabilities found
# pip-audit Django : wheels locales 0.5.0 installées, No known vulnerabilities found
# aiproviders et django-aiproviders restent hors index PyPI, donc sans advisory PyPI
```

Matrice locale supplémentaire :

```bash
# Python 3.10.22 / Django 4.2
python -m pytest python-aiproviders/tests
# 198 passed, 1 skipped
# skipped : ProviderKit config indexes unavailable

python -m pytest django-aiproviders/tests
# 98 passed, 5 skipped

# Python 3.14.10 / Django 5.2
python -m pytest python-aiproviders/tests
# 199 passed

python -m pytest django-aiproviders/tests
# 98 passed, 5 skipped
```

Wheels :

- `aiproviders-0.5.0` : 39 JSON providers, 14 JSON de définitions.
- Installation hors checkout dans `/tmp/aiproviders-wheels-j18e`.
- `FilesystemRegistry` charge `legal_assistant@1` et `contract_analysis@1`.
- `DjangoRegistry` s'importe depuis le wheel installé.

PostgreSQL local :

```bash
# conteneur jetable PostgreSQL 17.11, port 55432
AIPROVIDERS_TEST_POSTGRES=1 POSTGRES_HOST=127.0.0.1 POSTGRES_PORT=55432 \
  POSTGRES_DB=aiproviders POSTGRES_USER=aiproviders POSTGRES_PASSWORD=aiproviders \
  python -m pytest django-aiproviders/tests/test_concurrency.py
# 5 passed

AIPROVIDERS_TEST_POSTGRES=1 ... python -m pytest django-aiproviders/tests
# 103 passed
```

Python 3.14.10 / Django 5.2 : 199 tests Python réussis, 98 tests Django réussis et 5 ignorés.

## 5. CI

Dernière CI distante observée, sur le commit de départ, encore trompeuse :

- [Actions 51688399793](https://github.com/octolo/python-aiproviders/actions/runs/51688399793) : statut Success.
- Annotation : `Full audit (progressive)` `Process completed with exit code 2`, puis simple warning.

Changements CI locaux, non poussés :

- job `Full audit` bloquant, sans `continue-on-error` ;
- job `PostgreSQL concurrency` avec healthcheck ;
- `build` dépend désormais de `postgres` et `local-audit` ;
- audit Django via wheels locales (`scripts/audit.py --django-deps`) ;
- mypy inclut `tests/settings.py`.

Aucun run GitHub du working tree n'existe. La preuve PostgreSQL locale est verte. R43 reste incomplet tant que le job CI distant n'a pas exécuté ces tests.

## 6. Compatibilité, migrations, contraintes

- `prompt(...)`, `provider.prompt(...)`, `first=True/False` et la CLI restent en place. Le défaut historique est `first=False`.
- Durcissements : un paramètre d'appel ne peut plus élargir providers, tools ou plafonds.
- `has_usable_llm_response(..., intent="skill_selector")` accepte `skill_slug=null` et `skill_version=null`.
- Migration additive `0005_handle_request_fingerprint`. Les Handle sans empreinte gardent la comparaison instruction / skill / `skill_input`.
- `tests/settings.py` ne charge plus `python-dotenv`. `manage.py` conserve ce chargement optionnel.
- `AIPROVIDERS_PROFILE_PERMISSION` vide reste rétrocompatible. Une valeur configurée est revérifiée à chaque tour.
- Fenêtre de contexte : min(plafond configuré, `ModelSpec.context_window` si connu). Fenêtre inconnue : plafond conservateur configuré.

## 7. Risques résiduels et non vérifié

- Estimation locale de facturation : cache, reasoning tokens, devises et prix live peuvent différer.
- Un timeout d'outil n'annule pas un effet externe déjà parti.
- Les autorisations métier restent celles de l'application hôte.
- Catalogue et capabilities live des fournisseurs non interrogés.
- PostgreSQL `select_for_update` démontré localement. Les tests concurrents utilisent des barrières et événements.
- CI GitHub du working tree non exécutée.
- pip-audit ne peut pas noter les packages locaux absents de PyPI ; les wheels exactes 0.5.0 ont été installées avant l'audit des dépendances résolues.

**Décision :** le chantier n'est pas prêt production. Les invariants Python/Django, l'audit local et la concurrence PostgreSQL locale sont verts. La CI GitHub du working tree n'a pas tourné. Aucune release 0.6.0.

## Démo section 12

`django-aiproviders/tests/test_plan3_demo.py` :

- provider interdit en tête de découverte, jamais appelé ;
- analyse `contract_analysis`, brouillon `legal_drafting`, historique sans duplication ;
- `null`/`null` avec `allow_no_skill=true` : réponse générique ;
- profil exigeant un skill : `requires_skill_selection`, pas de génération ;
- backend interdit refusé ;
- replay puis 409 ;
- révocation de droit, autre utilisateur 404 ;
- admin Handle : coût `unknown`.

La concurrence PostgreSQL de l'étape 8 a été rejouée localement : 5 tests réussis.
