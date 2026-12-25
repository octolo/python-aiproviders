# Rapport de clôture — Plan 4 politique d'exécution unifiée

Date locale des vérifications : 25 décembre 2026.

## 1. Commits et fichiers

- Commit de départ : `09c501997f3b7e10a710c00f94644c278008bcbc` (`main`, version `0.5.0`). Ce HEAD est deux commits documentaires après la référence auditée `95eb0273fa7ede2f52370036156734cbc643a215`.
- Commit 0.6.0 poussé : `78cbc3a9dfc168f49f4c797b0bfa9a3ddda517b8` (`Unify execution policy and budgets, then bump both packages to 0.6.0.`).
- Version : `0.6.0`. Publication PyPI non effectuée.
- Aucune clé API, aucune donnée réelle, aucun appel LLM facturé. Providers, transports, tarifs et bases de test uniquement.
- Aucune migration ajoutée.

Fichiers modifiés :

- `python-aiproviders/src/aiproviders/agent.py`
- `python-aiproviders/src/aiproviders/contracts.py`
- `python-aiproviders/src/aiproviders/fallback.py`
- `python-aiproviders/src/aiproviders/policy.py`
- `python-aiproviders/src/aiproviders/providers/__init__.py`
- `python-aiproviders/src/aiproviders/providers/anthropic.py`
- `python-aiproviders/src/aiproviders/providers/bedrock.py`
- `python-aiproviders/src/aiproviders/providers/chat.py`
- `python-aiproviders/src/aiproviders/providers/google.py`
- `python-aiproviders/src/aiproviders/providers/llama.py`
- `python-aiproviders/src/aiproviders/providers/openai_compat.py`
- `python-aiproviders/src/aiproviders/routing.py`
- `django-aiproviders/src/django_aiproviders/services/assistants.py`
- `django-aiproviders/src/django_aiproviders/services/conversation.py`
- `django-aiproviders/src/django_aiproviders/services/summarization.py`
- `python-aiproviders/README.md`
- `python-aiproviders/docs/AI.md` (ligne vide exigée par `ruff format`)
- `python-aiproviders/docs/COMPAT_0.6.0.md`
- `python-aiproviders/docs/CONVERSATIONS.md`
- `python-aiproviders/docs/README.md`
- `python-aiproviders/docs/STABILIZATION.md`
- `python-aiproviders/docs/agent.md`

Fichiers ajoutés :

- `python-aiproviders/tests/test_plan4_policy.py`
- `django-aiproviders/tests/test_plan4_policy.py`
- `python-aiproviders/docs/PLAN_4_POLITIQUE_EXECUTION_UNIFIEE_AIPROVIDERS.md`
- `python-aiproviders/docs/RAPPORT_PLAN4_POLITIQUE_EXECUTION_UNIFIEE.md`

## 2. Baseline et reproductions avant correctif

Avant modification, HEAD a été vérifié. Le plan 3 et le rapport de clôture de `95eb027` ont été relus. Les défauts R01–R44 déjà corrigés n'ont pas été traités comme de nouveaux bugs.

| Environnement de départ | Résultat |
|---|---|
| Python 3.14.10, suite `python-aiproviders` | 198 réussis, 1 ignoré |
| Django 5.2.20 / SQLite | 98 réussis, 5 ignorés |

| ID | Avant | Après |
|---|---|---|
| P4-01 | Agent + Router explicite `[blocked, allowed]`, env `allowed` : `blocked` recevait `chat`, statut `completed`. | U01 : `blocked` n'est jamais appelé ; seul `allowed` l'est. |
| P4-02 | Router `max_tokens=10`, Agent `max_tokens=1000` : le contexte contenait `1000`. | U10 : plafond effectif `10` ; l'appel est refusé si le prompt ne tient pas. |
| P4-03 | `Agent(..., allowed_tools=[])` sans profil : le handler `lookup` était exécuté (`count=1`). | U06 : `PolicyDeniedError`, handler jamais appelé. |
| P4-04 | `max_output_tokens=1` : le transport recevait `None`, 5 tokens de sortie, `completed`. | U12 : le transport reçoit `1` ; une sortie supérieure n'est pas `completed`. |
| P4-05 | `budget.max_steps=0` exécutait encore `chat`. `budget.max_attempts=0` était ignoré. `policy.max_attempts=0` refusait déjà. | U15 : aucun appel, statut `max_steps`. U16 : aucune tentative. |
| P4-06 | Budget `0.01` USD : réserve 256 tokens, transport sans plafond, 10 000 tokens de sortie, coût local `0.0802`, `budget_exhausted` trop tard. | U18 : le cap de sortie finançable est envoyé. U21 : dépassement conservé, un seul appel, `budget_exhausted`. |
| P4-07 | `_bind_inherited_policy()` écrivait la policy héritée dans `self.policy`. | U08 : `self.policy` inchangée après runs successifs. |
| P4-08 | Lecture Django : usage de la dernière passe seulement, plafond summary non minimal, kwargs hors profil sans plafonds, `_finish_turn` remplaçait l'usage pré-tour. Confirmé. | U25–U28 : minimum, cumul, restant transmis, trace d'échec, policy legacy propagée. |
| P4-09 | Lecture compare/fallback. Confirmé par test : enveloppe et usage d'échec à unifier. | U23–U24 : un budget/deadline global ; un échec sans usage épuise le restant strict. |

Les tests U01–U29 ont d'abord été écrits pour échouer sur ces cas, puis les correctifs ont été appliqués. Aucune assertion historique n'a été retirée.

## 3. Décisions de fusion de policy

- `None` : pas de contrainte à ce niveau.
- Liste ou ensemble vide : interdiction complète.
- `0` numérique : plafond réel.
- Allowlists : intersection. Plafonds : minimum des valeurs définies (`strictest_limit`).
- Pas de `or` / `setdefault` lorsqu'une valeur vide ou nulle a un sens.
- Sources fusionnées pour un run : `Agent.policy`, Router explicite, runner hérité, contexte parent, `AIPROVIDERS_ALLOWED_PROVIDERS`, `Agent.allowed_tools`.
- Routes : conflit `provider` ou `model` → `ValueError`. Capacités : union. `tier` : préférence, `left.tier or right.tier`, conformément au contrat existant des profils (`summarize` balanced vs route router light).
- Un run copie la policy. Il ne mute pas `Agent.policy`, les collections de l'appelant, ni les routes d'un Router partagé.
- `max_attempts` reste un plafond Router **par appel**. `max_attempts=0` refuse avant dispatch.
- `max_steps=0` : aucune exécution agentique, y compris selector/planner.
- Budget monétaire strict : prix du modèle **effectif**. Prix inconnu ≠ 0. Devise autre que USD refusée. Arrondi `ROUND_FLOOR`.
- Compare : une enveloppe et une deadline. Échec sans usage sous budget strict → restant mis à 0.
- Django : le plafond de tour couvre pré-summary, run métier et post-summary, sauf `conversation.policy["summary_budget_independent"]=True`.
- Les Handles `conversation_summary` ne prennent pas la propriété du run actif.

## 4. Fonctions et chemins unifiés

| Rôle | Fonction / chemin |
|---|---|
| Intersection et plafonds | `aiproviders.policy.strictest_limit`, `intersect_allowlists`, `parse_limit`, `env_allowed_providers`, `affordable_output_tokens` |
| Copie / validation / fusion | `routing.copy_policy`, `validate_routing_policy`, `merge_policies`, `merge_routes`, `apply_env_allowlist` |
| Policy du run | `Agent._resolve_run_policy`, `Agent._apply_policy_budget`, `Agent._effective_runner` |
| Tools | `Agent._effective_tools`, `AIProviderBase._available_tool_names`, `run_tool` |
| Guard transport | `AIProviderBase._ensure_policy_allows_call` (env même sans contexte) |
| Plafond de sortie | `effective_output_limit`, `Chat`/`openai_compat`/`google`/`anthropic`/`bedrock`/`llama` |
| Compare | `fallback.prompt_compare`, `_remaining_compare_budget` |
| Django tour | `conversation_turn_budget`, `remaining_after_usage`, `add_usage`, `_summary_budget`, `_prompt_kwargs`, `_compact_after_turn` |
| Fenêtre | `_model_context_window` : minimum des fenêtres connues des candidats autorisés |

## 5. U01–U32

| ID | Statut local | Preuve |
|---|---|---|
| U01 | Passé | `test_u01_env_allowlist_blocks_explicit_router_without_profile` : aucun appel `blocked`. |
| U02 | Passé, CLI non invoquée en sous-processus | Runner hérité, `prompt(first=True/False)`, `provider.prompt`. La CLI `aiproviders prompt` appelle `helpers.prompt`. |
| U03 | Passé | Env vide ou intersection vide : aucun appel. |
| U04 | Passé | Profil restrictif : provider `blocked` jamais appelé. R01–R09 rejoués. |
| U05 | Passé | Routes `provider`/`model` contradictoires refusées avant transport. |
| U06 | Passé | `allowed_tools=[]` : handler `0`. |
| U07 | Passé | Intersection tools + `run_tool` sous contexte. |
| U08 | Passé | Agent réutilisé : `self.policy` identique ; runner B n'utilise pas `p1`. |
| U09 | Passé | Deux threads, budgets `1000` et `2000` isolés. |
| U10 | Passé | Minimum `10` dans les deux ordres Router/Agent. |
| U11 | Passé | `0`, booléen, NaN, négatif : refus, jamais illimité. |
| U12 | Passé | Transport reçoit `1` ; sortie `5` → statut non `completed`. |
| U13 | Passé | Cap envoyé `<= 3`. |
| U14 | Passé | `supports_output_limit=False` : aucun envoi. |
| U15 | Passé | `max_steps=0` : aucun appel, statut `max_steps`. |
| U16 | Passé | `max_attempts=0` policy et budget : aucun appel. |
| U17 | Passé | Deadline `0` avant selector ; tool après échéance non invoqué. |
| U18 | Passé | Cap monitored `<=` tokens finançables au tarif synthétique gpt-4.1. |
| U19 | Passé | Modèle forcé sans prix : refus, pas d'estimation du modèle par défaut. |
| U20 | Passé | Prompt rendu trop cher : aucun transport. |
| U21 | Passé | 10 000 tokens conservés, un appel, `budget_exhausted`. |
| U22 | Passé | JSON invalide sous budget coût : exception ; ledger d'appel non remis à zéro côté provider. Couverture plus étroite que le produit cartésien selector/fallback. |
| U23 | Passé | Compare : premier provider en échec, second au plus une fois. |
| U24 | Passé | Deadline compare : `scaleway` non relancé. |
| U25 | Passé | Summary : chaque passe `<= 300` ; cumul `300` si deux passes. |
| U26 | Passé | Restant `0` : aucun summary après le run métier. Budget indépendant : summary post-tour et `summary_budget=independent`. |
| U27 | Passé | Summary invalide : Handle +1, usage 12, aucun `ConversationSummary` nouveau. |
| U28 | Passé | Sans profil : `max_tokens=40`, `max_cost=0.5` transmis. Fenêtre candidats `min(8192, 1024)=1024`. |
| U29 | Passé | Replay même `request_id` : un seul appel, `replayed=True`. Droits/scopes : R25, R26, R38. |
| U30 | Passé localement et en CI | Suites historiques + `test_plan3_security.py` Python/Django + démo plan 3. |
| U31 | Passé localement et en CI | PostgreSQL 17.11 : 5 tests de concurrence, 0 skip. Suite Django PostgreSQL : 108 réussis. Job CI PostgreSQL concurrency : success. |
| U32 | Passé localement et en CI | Matrice 3.10/4.2 et 3.12/5.2, PostgreSQL, audit bloquant, typing et wheels 0.6.0. Run GitHub Actions 51774822923 : success. |

Matrice croisée réellement exécutée : `test_cross_legacy_router_allowlist_matrix` (env `None` / vide / `allowed` / `blocked` × Router explicite). Les autres combinaisons (profil, tools, limites, selector, fallback, Django) sont couvertes par les tests U/R nommés, pas par le produit cartésien complet.

## 6. R01–R44

Rejoués localement après les correctifs Plan 4. Les tests portent les mêmes identifiants que le plan 3.

| ID | Résultat local |
|---|---|
| R01–R14, R16, R18–R24, R29–R30 | Passés (`python-aiproviders/tests/test_plan3_security.py` et suites associées). |
| R15 | Passé : `test_invalid_json_still_records_usage`. |
| R17 | Passé : `test_chat_completion_forwards_max_output_tokens`. |
| R25–R28, R31–R38 | Passés (`django-aiproviders/tests/test_plan3_security.py`). |
| R39–R41 | Passés localement sur PostgreSQL : 5 tests, 0 skip. |
| R42 | Passé localement : `python scripts/audit.py` exit 0. |
| R43 | Passé localement sur PostgreSQL. CI GitHub à confirmer après push. |
| R44 | Passé localement : migrations jusqu'à `0005`, APIs historiques, wheels 0.6.0 hors checkout. |

## 7. Résultats réels

### Passé localement

Environnements locaux : macOS, Python 3.10.22 / Django 4.2.30, Python 3.12.16 / Django 5.2.20, Python 3.14.10. Conteneur PostgreSQL 17.11 sur le port `55432`.

| Contrôle | Résultat |
|---|---|
| Python 3.10 | 226 réussis, 1 ignoré |
| Python 3.12 | 227 réussis |
| Django 4.2 / SQLite | 103 réussis, 5 ignorés |
| Django 5.2 / SQLite | 103 réussis, 5 ignorés |
| Suite Django PostgreSQL / 3.12 | 108 réussis, 0 ignoré |
| Concurrence PostgreSQL | 5 réussis |
| Ruff lint / format | OK |
| Mypy Python | 49 fichiers, 0 erreur |
| Mypy Django | 45 fichiers, 0 erreur |
| Xenon | seuils C / B / A respectés |
| Vulture | OK |
| Bandit `-ll -ii` | exit 0 |
| pip-audit | aucune vulnérabilité connue ; paquets locaux 0.6.0 hors PyPI |
| `python scripts/audit.py` | `All executed checks passed.` |
| Wheels | `aiproviders-0.6.0` et `django-aiproviders-0.6.0`, `twine check` PASSED |

Couverture audit : Python 81 %, Django 75 %.

### Passé en CI

Run [Tests #9](https://github.com/octolo/python-aiproviders/actions/runs/51774822923) sur `78cbc3a` : `completed` / `success`, 2 min 37 s. Les 11 jobs ont réussi :

- Python 3.10 / Django 4.2
- Python 3.12 / Django 5.2
- Lint (Ruff, Vulture, Mypy, Xenon)
- Security python-aiproviders
- Security django-aiproviders
- PostgreSQL concurrency
- Full audit
- Radon maintainability
- Build python-aiproviders
- Build django-aiproviders
- Install built wheels in a clean environment

Avertissements restants : actions `actions/checkout@v4`, `actions/setup-python@v5`, `actions/upload-artifact@v4` et `actions/download-artifact@v4` ciblent encore Node.js 20.

### Non exécuté

- CLI invoquée comme processus `aiproviders prompt`.
- Appels fournisseurs réels, catalogues live, facture réelle.
- Produit cartésien complet des restrictions × limites × points d'entrée.
- Tag `v0.6.0` et publication PyPI.

## 8. Limites restantes et hypothèses non vérifiées

- Un plafond monétaire local borne la requête préparée et les prix connus. Reasoning tokens, cache, devise réelle et frais externes peuvent diverger de la facture.
- Un timeout d'outil n'annule pas un effet externe déjà commencé.
- Une réponse arrivée après deadline est tracée ; la requête déjà transmise n'est pas annulée.
- Si l'usage manque après une tentative facturable, le restant strict passe à 0. Cela peut arrêter un candidat suivant même si l'échec était réellement gratuit.
- Django packe avec le minimum des fenêtres connues. Si aucune fenêtre n'est connue, le plafond configuré conservateur est conservé. Le core ne rejoue pas un second packing Django après fallback vers un modèle plus petit au-delà de cette borne conservatrice.
- `summary_budget_independent` est une option de policy conversation, pas un réglage HTTP client.
- U22 ne rejoue pas à lui seul selector + fallback + coût inconnu dans un seul scénario.
- Cette stabilisation ne certifie pas une application hôte, ses droits, ni sa gouvernance des données.

## 9. Definition of done

- P4-01 à P4-07 ne se reproduisent plus sur les tests U correspondants. P4-08 et P4-09 ont été confirmés puis corrigés.
- Policy et plafonds effectifs calculés avant selector, planner, tools, compare, summary et transport.
- `Agent.policy` n'est plus mutée par un runner hérité.
- Le maximum de sortie calculé est envoyé ; le mode strict refuse un transport incapable de l'imposer.
- Les usages summary pré/post sont agrégés ; un summary invalide conserve une trace.
- PostgreSQL local : concurrence exécutée, 0 skip.
- Documentation des plafonds stricts, de `max_attempts`, de la deadline et du budget de tour Django.
- Aucun P0 ouvert sur les preuves locales. P1 restants documentés ci-dessus. Version `0.6.0`. Pas de tag ni de publication PyPI.
