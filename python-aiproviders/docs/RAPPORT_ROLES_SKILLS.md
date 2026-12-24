# Rapport de clôture — rôles, skills et assistants métier

Date locale des vérifications : 24 décembre 2026.

## État

Lots 0 à 4 sont implémentés à partir de `99de8c6`.
La version des packages reste `0.5.0`. Le commit local est demandé ; aucun push
ni release n'a été demandé. La migration `0004_conversation_profile_digest_and_more`
a été créée par l'utilisateur ; elle n'a pas été régénérée ici.

## Décisions

- Les définitions JSON sont la source de vérité pour Python et Django.
- Un profil et un rôle sont épinglés à la création. Le skill se choisit à chaque tour.
- Un backend ou un skill hors politique est refusé en HTTP 403, sans élargir l'allowlist.
- L'avertissement admin de capacités lit les providers configurés. Il ne simule pas une disponibilité live.
- La CI wheel exige les schémas et JSON par défaut des définitions, puis charge `FilesystemRegistry`.
- SQLite reste insuffisant pour démontrer `select_for_update`.

## Commandes et résultats

```bash
# Python 3.12.16 / 3.10.22 / 3.14.10
python -m pytest   # python-aiproviders : 167 passed
python -m pytest   # django-aiproviders : 77 passed
python manage.py check
python -m ruff check .
python -m mypy --config-file python-aiproviders/mypy.ini python-aiproviders/src
DJANGO_SETTINGS_MODULE=tests.settings PYTHONPATH=django-aiproviders/src:django-aiproviders \
  python -m mypy --config-file django-aiproviders/mypy.ini django-aiproviders/src
python -m xenon python-aiproviders/src --exclude '*/migrations/*' --max-absolute C --max-modules B --max-average A
python -m xenon django-aiproviders/src --exclude '*/migrations/*' --max-absolute C --max-modules B --max-average A
python -m vulture python-aiproviders/src --min-confidence 90 --exclude '*/migrations/*'
python -m vulture django-aiproviders/src --min-confidence 90 --exclude '*/migrations/*'
python -m build
```

- Python : 167 passed sur 3.10, 3.12 et 3.14.
- Django : 77 passed sur 3.10, 3.12 et 3.14 ; 79 passed sur PostgreSQL, dont les tests concurrents.
- Ruff, mypy, xenon, vulture : succès local.
- Wheel `aiproviders-0.5.0` : 39 JSON providers, 14 JSON de définitions, schémas et exemples juridiques présents.
- Installation hors checkout : `FilesystemRegistry` charge `legal_assistant@1` et `contract_analysis@1`.
- GitHub Actions n'a pas été relancé.

## Lots

| Lot | Statut |
|---|---|
| 0 Stabilisation | Corrigé, avec les limites de `STABILIZATION.md` |
| 1 Contrats Python | Livré et testé |
| 2 Exécution rôle/skill | Livré et testé |
| 3 Django ORM, import, admin | Livré ; migration 0004 fournie par l'utilisateur |
| 4 Conversations et démo juridique | Livré ; démo section 11 avec providers simulés |

## Fichiers

Le working tree ajoute notamment `aiproviders.definitions`, les skills
d'exécution, `DjangoRegistry`, les modèles Role/Skill/Profile, l'admin, les
commandes d'import/export, la démo `tests/test_legal_demo.py`, et la
documentation `DEFINITIONS.md`, `COMPAT_0.6.0.md`, `STABILIZATION.md`.

## Limites et suite

- Hors MVP : streaming, RAG, composition multi-skills, jobs asynchrones.
- CI GitHub et release restent à autoriser.
- Prochaine étape, seulement si demandée : push, PR, CI distante, puis bump 0.6.0.
