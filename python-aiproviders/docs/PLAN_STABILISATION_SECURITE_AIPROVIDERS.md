# AIProviders — Plan 3 : stabilisation, sécurité et préparation production

**Date :** 25 décembre 2026  
**Dépôt :** [octolo/python-aiproviders](https://github.com/octolo/python-aiproviders)  
**Référence auditée :** [892de24f7e35f9bad26fa44168f2f81b339024e5](https://github.com/octolo/python-aiproviders/commit/892de24f7e35f9bad26fa44168f2f81b339024e5)  
**Cible indicative :** 0.6.0, après validation. Les distributions étaient encore en 0.5.0 dans la CI auditée.  
**Destinataire :** Grok ou tout agent de développement travaillant sur le dépôt.

## 0. Mission et périmètre

Ce document complète, et ne remplace pas, les deux plans précédents :

1. `PLAN_AMELIORATION_AIPROVIDERS.md` : fondations, découplage agent/provider/modèle, routing, mémoire, summarisation, traces, compatibilité ;
2. `PLAN_IMPLEMENTATION_ROLES_SKILLS_AIPROVIDERS.md` : contrats métier, rôles, skills, profils, registres JSON et Django, workflow, modèles et administration.

Le troisième plan est exclusivement une passe de stabilisation. La base architecturale est satisfaisante. Ne pas introduire de RAG, de multi-agents, de changement fondamental des schémas ou de réécriture du moteur dans ce lot.

**Objectifs :**

- empêcher tout appel à un provider interdit, y compris au moment de la sélection du skill et de la summarisation ;
- considérer les politiques techniques comme des restrictions appliquées par le code, jamais comme de simples instructions de prompt ;
- assurer que les plafonds de consommation, les formats, les droits et les contraintes de profil sont effectivement respectés ;
- garantir que les conversations sont isolées, cohérentes et récupérables ;
- rendre les résultats d'audit et la CI suffisamment représentatifs pour autoriser une release.

### Instructions de travail

- Examiner le HEAD et les modifications locales avant de commencer. Les références de lignes ci-dessous sont celles de `892de24` et pourront évoluer. Reproduire chaque anomalie sur le HEAD ; ne pas corriger une deuxième fois une panne déjà résolue.
- Lire les deux plans précédents, `python-aiproviders/docs/STABILIZATION.md`, `RAPPORT_ROLES_SKILLS.md`, `DEFINITIONS.md`, les notes de compatibilité et le code/tests concernés.
- Commencer chaque lot par un test de régression qui échoue pour la bonne raison ; le faire passer par un correctif ciblé. Ne jamais modifier les assertions pour masquer une faute.
- Maintenir les appels historiques `prompt(...)`, `provider.prompt(...)`, `first=True/False` et la CLI. Les nouveaux paramètres de sécurité doivent fonctionner également sans Django.
- Les exemples de signatures et structures de ce plan sont des propositions, non des API garanties. Adapter les détails au code existant et documenter les arbitrages.
- Tous les tests automatiques emploient des fixtures synthétiques et des transports simulés : pas de clé API nécessaire, pas de requêtes LLM facturées.
- Ne pas effectuer de push, publier de package, taguer une release ou modifier la version sans l'autorisation correspondante. Ne jamais prétendre avoir exécuté des tests non lancés.

## 1. État de départ et preuves

### 1.1. Acquis à préserver

Les rôles, skills et profils sont effectivement implémentés. Le core possède `ProfileResolver`, `FilesystemRegistry`, `InMemoryRegistry`, `SkillSelector`, `SkillWorkflowExecutor` et des schémas JSON. Django apporte `DjangoRegistry`, les modèles `Role`, `Skill`, `AssistantProfile`, les relations, l'administration, les imports/exports, les conversations et les snapshots versionnés.

La migration 0004 et les nouveaux tests constituent une bonne base. Le moteur de workflow exécute les étapes dans l'ordre choisi par le serveur et transmet les résultats intermédiaires. Le registre Python et Django partagent les mêmes contrats canoniques. Garder cette séparation et le principe **un profil/rôle métier et zéro ou un skill principal par demande**.

### 1.2. CI réellement observée

[Exécution GitHub Actions 51688399793](https://github.com/octolo/python-aiproviders/actions/runs/51688399793), sur le commit ci-dessus :

| Environnement | Tests Python | Tests Django |
|---|---:|---:|
| Python 3.10 / Django 4.2 | 168 réussis, 1 ignoré | 77 réussis, 2 ignorés |
| Python 3.12 / Django 5.2 | 169 réussis | 77 réussis, 2 ignorés |

Lint, Mypy du job principal, vérifications système/migrations, scans de sécurité dédiés, construction et installation des wheels : jobs déclarés réussis.

**Nuance importante :** le job `Full audit (progressive)` a une conclusion verte mais son étape d'audit contient des erreurs et un code de sortie non nul ; le workflow les signale sous forme d'avertissement. Les logs mentionnent notamment :

- audit dépendances Django : impossibilité de résoudre `aiproviders>=0.5.0` sur l'index consulté (seule 0.2.0 y était visible) ;
- typage : `tests/settings.py`, import `dotenv` introuvable ; valeur `Path` dans une configuration annotée comme dictionnaire de chaînes ;
- tests concurrents PostgreSQL ignorés car le SGBD utilisé dans ce job de test n'est pas PostgreSQL.

Ne pas interpréter le statut vert comme un audit complet sans erreur. Vérifier les logs à chaque itération.

### 1.3. Qualification des constats

| ID | Priorité | Preuve au 25/12/2026 | Sujet |
|---|---|---|---|
| SEC-01 | P0 | Reproduit avec providers simulés, router explicite et hérité | Le sélecteur peut utiliser un provider interdit par le profil |
| SEC-02 | P0 | Reproduit avec provider simulé, contexte réel de l'agent | Un budget de run augmente le plafond du router |
| SKL-01 | P1 | Reproduit | `allow_no_skill=false` contourné par une action forcée |
| SKL-02 | P1 | Reproduit | Format déclaré d'un skill simple ignoré par le planner |
| SKL-03 | P1 | Reproduit au niveau du schéma, du sélecteur et de la fonction de contrôle de réponse | Le choix valide « aucun skill » est considéré comme réponse vide |
| SEC-03 | P0/P1 | Lecture de code ; ajouter régression Django | Droits d'utilisation d'un profil non revérifiés à chaque tour |
| SEC-04 | P1 | Lecture de code / tests à compléter | Politique effective, capacités modèle, traces, scopes, outils, fallback multi-clés |
| MEM-01 | P1 | Lecture de code | Snapshot vide rechargé : risque de double envoi du message courant |
| MEM-02 | P1 | Lecture de code | Fenêtre contextuelle forfaitaire et usage/budget du résumé hors budget global |
| CONV-01 | P1 | Lecture de code | Empreinte d'idempotence incomplète |
| CONV-02 | P1 | CI et lecture de code | Transactions, snapshots et récupération à éprouver sur PostgreSQL |
| CI-01 | P0 pour release | Logs GitHub | Audit progressif non bloquant et tests PostgreSQL ignorés |

Les cinq premiers constats ont été reproduits localement avec le code Python de la référence et des doubles de providers, sans installer l'intégralité de ProviderKit ni appeler d'API réelle. Les constats Django ne constituent pas une preuve par exécution : Grok doit les confirmer avec les tests Django correspondants. Ne pas présenter les points à vérifier comme des fuites ou des incidents avérés.

## 2. Invariants de sécurité à imposer partout

- **Fail closed.** Aucun appel, aucune sélection, aucun outil ou fallback si la politique effective ne permet aucun candidat.
- `None` signifie « contrainte non définie à ce niveau » ; une liste vide signifie « aucune autorisation ». Ne jamais employer `value or default` pour fusionner des valeurs où vide ou zéro ont un sens.
- La politique effective est l'intersection des autorisations serveur (environnement, application, tenant, profil publié, conversation, run), avec la limite numérique la plus restrictive. Un texte utilisateur, le rôle métier, un skill, le planner ou une réponse LLM ne confèrent jamais des droits supplémentaires.
- Un choix utilisateur de modèle/provider/skill constitue au mieux une restriction ou une préférence autorisée, pas un moyen d'élargir la politique.
- Le serveur détermine l'identité, le scope, les secrets et les permissions. Un rôle métier ne vaut ni rôle Django ni identité professionnelle vérifiée.
- Résoudre la politique **avant toute transmission de données à un transport LLM ou tool**, y compris les opérations internes et les tentatives de fallback.
- Les définitions publiées sont immuables par version. Les références et restrictions utilisées au cours d'un run doivent être connues, auditables et isolées.
- Un run est un contexte indépendant. Deux requêtes concurrentes ne partagent pas leur rôle, skill, budget, state, credentials sélectionnés ou traces.
- Un échec, un dépassement ou un résultat incomplet ne doit jamais être présenté comme une réussite.
- Les limites monétaires sont des estimations locales tant que le fournisseur ne garantit pas la facturation. Ne pas promettre un plafond absolu de facture ni un time-out capable d'annuler tout effet externe.

## 3. Lot A — Sécuriser le routing avant le premier appel

### A1. SEC-01 — Corriger le sélecteur appelé avant le router effectif (P0)

**Fichiers :** `python-aiproviders/src/aiproviders/agent.py`, `definitions/resolver.py`, `routing.py`, `runtime.py`, `fallback.py`, `skills/selector.py`. Voir [agent.py L154-L170](https://github.com/octolo/python-aiproviders/blob/892de24f7e35f9bad26fa44168f2f81b339024e5/python-aiproviders/src/aiproviders/agent.py#L154-L170).

**Cause observée :** dans `Agent.run()`, `_prepare_business()` résout le profil mais déclenche `_maybe_select_skill()` avant la construction et le binding du runner effectif. `AIProviderBase._call_llm()` utilise le runner courant ou le provider hôte. Un runner hérité peut encore appliquer uniquement l'allowlist de départ. Le filtrage de l'exécution ultérieure ne répare pas une transmission déjà effectuée.

**Reproduction simplifiée :**

- provider hôte et premier candidat : `blocked` ;
- deuxième candidat : `allowed` ;
- router initial autorise les deux ;
- profil : `allowed_providers=["allowed"]`, sélection automatique ;
- réponse simulée du selector : `legal_drafting@1`.

Trace observée :

```text
blocked  -> skill_selector
allowed  -> planner
allowed  -> generate
```

Le parcours Django normal filtre déjà les backends selon la politique de conversation en amont : le défaut a été démontré dans le core Python. Il faut néanmoins verrouiller l'invariant pour toutes les entrées, pas compter uniquement sur la façade Django.

**Implémentation :**

1. Séparer la résolution pure (profil, rôle, candidats, contraintes serveur) de toutes les opérations exécutant un LLM.
2. Calculer la politique effective avec le router explicite **ou hérité**, l'environnement, les contraintes d'application, le profil et les restrictions de run. Conserver les contraintes de l'ancienne politique même lorsque `Agent.policy` n'est pas renseigné.
3. Construire le contexte et router effectifs ; binder les deux avant la sélection. Aucun selector, planner, exécuteur ou tool ne sera appelé hors de ce contexte.
4. Si un skill est sélectionné, réduire éventuellement actions et tools ; ne jamais élargir les providers, budgets ou autres autorisations. Réutiliser la session de routing et ses traces, ou propager explicitement l'état de tentative et le dernier provider réellement utilisé.
5. Pour un provider direct sans router, vérifier sa compatibilité avant appel (et appliquer les contraintes de modèle/tier de route lorsqu'elles sont pertinentes). Si une route impose un autre provider non accessible, signaler une erreur typée plutôt que l'ignorer.
6. Ajouter une défense en profondeur au point de dispatch/transport commun : un provider ou modèle absent de la politique active ne peut pas recevoir le payload. Ne pas utiliser une invocation directe de transport comme voie de contournement.
7. Empêcher toute élévation de droits via une mutation de sets/dicts partagés, un runner custom ou une réponse LLM. Les runners custom doivent respecter le contrat d'autorisation ; documenter le périmètre de confiance d'un appel Python bas niveau.
8. Ne pas transformer tous les refus en « clé API manquante ». Utiliser une erreur de politique claire et des informations publiques non sensibles.

Schéma cible (noms indicatifs) :

```mermaid
flowchart TD
    A[Request + identité et scope serveur] --> B[Résolution pure profil/rôle/candidats]
    B --> C[Intersection contraintes et validation]
    C --> D{Candidats autorisés ?}
    D -- Non --> X[Refus sans appel externe]
    D -- Oui --> E[Binding contexte et routeur effectifs]
    E --> F[Sélection zéro ou un skill]
    F --> G[Réduction actions et outils]
    G --> H[Planner et exécution]
    H --> I[Validation résultat et traces]
    I --> J[Persistance / mémoire]
```

**Tests bloquants :** router explicite, router hérité via `prompt_first`, `first=False`, comparaison, provider direct, scope Django, modèle forcé, selector et summarizer. Assertions sur les appels transport : aucun payload ne doit atteindre `blocked`, et pas seulement sur le nom retourné dans la réponse. Tester une intersection vide et une tentative d'élargissement via les paramètres du client. Vérifier la route `skill_selector` (provider/modèle/tier/capabilities/attempts) avant la sélection.

### A2. SEC-04a — Capacités réelles, route et fallback (P1)

**Fichiers :** `routing.py`, `definitions/resolver.py`, `providers/chat.py`, transports, `fallback.py`.

La validation actuelle des candidats filtre notamment les tools requis ; contrôler aussi la faisabilité des opérations. Une capability générique `chat` ou `structured_json` ne prouve pas qu'un modèle supporte tous les formats/actions/schémas. La vérification doit tenir compte de la route et de l'étape effective.

- Déterminer les capacités obligatoires à partir de l'action, du format, du modèle et du schéma demandé ; compléter les exigences du profil, sans les annuler. Ne pas déduire qu'un modèle prend en charge les structured outputs parce que le provider en prend certains en charge.
- Appliquer le tier/modèle de la politique et définir précisément les overrides de requête autorisés. Route obligatoire et préférence doivent être distinguées ; un override incompatible doit être refusé.
- Lors du fallback, n'essayer que des candidats compatibles et autorisés ; revalider budget, délai et restrictions pour chaque tentative. Si le catalogue de modèles est indisponible, documenter comment les modèles configurés sont validés ; ne pas traiter aveuglément une exception comme une garantie de compatibilité.
- Un workflow ne doit pas démarrer s'il est déjà possible de constater qu'une étape indispensable ne dispose d'aucune route compatible. Distinguer une impossibilité connue d'une panne live en cours de workflow.
- Conserver le fallback multi-clés, mais isoler la sélection des configurations par run/tentative : `routing.py:_run_with_config` et `fallback.py:prompt_compare` mutent l'index de configuration du provider et le restaurent. Vérifier la sûreté en concurrence (instanciation isolée, état contextuel ou protection explicite selon ProviderKit). Un simple `finally` de restauration ne prouve pas l'absence de race entre deux appels sur une instance partagée.
- Le clonage d'un Router ne doit pas laisser le wrapper `prompt_first()` attribuer le résultat au provider d'origine ou au dernier provider du selector. Les traces d'appel réellement réalisées font foi.
- Distinguer erreurs d'autorisation, modèle incompatible, absence de configuration, quota, délai, sortie structurée invalide et erreur outil. Un refus de politique, une limite de budget ou une action interdite ne déclenche pas un fallback élargissant la politique.

**Tests :** modèle texte refusé avant appel JSON, route par action, modèle forcé incompatible, deuxième clé puis deuxième provider autorisés, aucune clé hors politique, isolation de deux runs partageant un provider, attribution finale et traces correctes après changement de provider.

## 4. Lot B — Budgets fiables et limites non contournables

### B1. SEC-02 — Intersection des plafonds de budget (P0)

**Fichier :** [agent.py L508-L513](https://github.com/octolo/python-aiproviders/blob/892de24f7e35f9bad26fa44168f2f81b339024e5/python-aiproviders/src/aiproviders/agent.py#L508-L513), puis `definitions/resolver.py`, `RoutingPolicy` et contrats.

Reproduction avec le contexte effectif observé dans le faux provider :

```python
policy = RoutingPolicy(max_tokens=10)
agent = Agent(provider, policy=policy)
agent.run(
    RunRequest("draft", intent="chat"),
    budget={"max_tokens": 1000},
)
# Observé : current_execution_context().budget["max_tokens"] == 1000
# Attendu : 10 au maximum.
```

`_apply_policy_budget()` utilise `setdefault()`, donc une valeur fournie par le caller peut empêcher l'application du plafond. La correction doit fonctionner même sans profil. Examiner également les fusions du router hérité et la valeur `self.allowed_tools or _policy_tools(...)`, qui peut confondre ensemble vide et absent.

**Règle générale :** la valeur maximale effective est le minimum des valeurs définies, sans traiter zéro comme absent. Les allowlists sont des intersections, également avec le vide.

```python
def strictest_limit(*values):
    defined = [v for v in values if v is not None]
    return min(defined) if defined else None
```

Il s'agit d'un principe, pas d'une signature à imposer. Valider à l'entrée les types, les valeurs non finies, les nombres négatifs et les booléens inattendus. Pour les budgets zéro, définir et tester « aucun appel facturable » ; ne pas convertir zéro en illimité. Pour les max_steps/max_attempts, définir si zéro est refusé à la validation ou signifie zéro tentative, jamais illimité. Le plafond de durée est calculé à partir du démarrage du run et du minimum des échéances ; ne pas remettre le compteur à zéro après la sélection.

**Dimensions :** max_tokens, max_output_tokens si exposé, max_cost, max_steps, max_attempts, deadlines, tools autorisés. Vérifier les plafonds de comparaison globale et non uniquement par candidat. Les budgets du profil ne doivent jamais rendre une politique serveur moins stricte.

### B2. SEC-02b — Autorisation avant transport et comptabilité (P0/P1)

**Fichiers :** `providers/__init__.py:_check_budget`, `providers/chat.py:_chat_completion`, `pricing.py`, `contracts.py:ExecutionContext`, `runtime.py:remaining_timeout`, adaptateurs SDK/HTTP.

Le correctif précédent a ajouté un contrôle avant appel et une limite de sortie. Il reste à consolider le caractère effectif de cette limite : l'estimation de payload actuelle porte sur instruction/conversation/context, alors que le prompt rendu ajoute des instructions système, les rôles/skills, catalogues, schémas et autres éléments. Le contrôle de coût tient notamment compte de l'usage déjà connu mais ne réserve pas toujours le coût prévisionnel du prochain appel. Ces constats sont à vérifier sur le HEAD.

1. Préparer d'abord la route et le modèle effectifs, puis rendre les messages et le schéma.
2. Estimer les tokens à partir de la requête réellement envoyée ; utiliser un tokenizer spécifique si disponible, sinon une estimation conservatrice et documentée. Inclure système, rôle, skill, workflow, historique, summary, catalogues/schéma/outils et overhead du protocole qui peut être estimé.
3. Calculer la réserve de sortie maximale compatible avec le budget restant et les limites du modèle. Transmettre au SDK/HTTP le paramètre approprié ; ne pas supposer que tous les providers l'interprètent de façon identique.
4. Si un budget monétaire strict est actif, estimer le coût de l'entrée et de la réserve de sortie avec le **modèle effectivement utilisé** et la devise explicite. Modèle ou prix inconnu, composante non estimable, ratio de conversion absent : refuser ou utiliser un modèle autorisé à coût connu selon politique explicite ; ne pas substituer zéro.
5. Pour chaque appel, enregistrer l'estimation avant envoi et l'usage réel retourné après, même en cas de JSON invalide, fallback ou réponse partielle. Les estimations doivent rester distinguées des mesures et des coûts inconnus.
6. Si le fournisseur retourne plus de tokens que prévu, signaler `budget_exhausted`, conserver la trace/usage et ne pas continuer. Une estimation locale ne peut garantir une facture exacte (cache, reasoning tokens, tarification, frais et taux peuvent différer).
7. Un budget/délai insuffisant avant envoi doit produire une erreur/statut typé cohérent, ne pas déclencher des appels impossibles ni devenir `completed`. Distinguer refus avant appel et dépassement découvert après réponse.
8. Appliquer le temps restant aux transports, SDK, retries et tools lorsque leurs contrats le permettent. Limiter le nombre d'essais et le backoff dans le temps restant. Après une réponse tardive, ne pas lancer de nouvelle étape.
9. Utiliser une comptabilité par `run_id` partagée par selector, planner, workflow, tools (si facturables), tentatives, et opérations de mémoire liées au tour. Si une opération a un budget distinct, l'expliciter et l'agréger dans le coût total du tour sans double comptage. Voir lot E pour la summary.
10. Vérifier le traitement des usages inconnus : coût total inconnu n'est pas zéro ; un coût connu partiel peut être affiché séparément. Éviter la double attribution de l'usage à un ancien modèle/provider.

**Tests :** plafond 10 vs demande 1000 ; deux politiques concurrentes ; budget strict zéro ; première entrée trop grande après ajout du rôle ; coût prévisionnel supérieur au restant ; modèle forcé à prix inconnu alors que le modèle par défaut est connu ; JSON invalide facturé ; retries/selector consommant le budget ; max_attempts et délai dépassés ; limite de sortie transmise pour chaque transport supporté. Fournir des chiffres synthétiques déterministes et assertions sur le nombre d'appels et les budgets restants.

## 5. Lot C — Comportement des skills et contrats de sortie

### C1. SKL-01 — Respecter systématiquement allow_no_skill (P1)

**Fichiers :** `definitions/resolver.py:_select_unspecified`, `agent.py:_selection_gate`, `_maybe_select_skill`, `_dispatch`. Voir [agent.py L426-L432](https://github.com/octolo/python-aiproviders/blob/892de24f7e35f9bad26fa44168f2f81b339024e5/python-aiproviders/src/aiproviders/agent.py#L426-L432).

Configuration reproduite :

```json
{
  "selection": {
    "mode": "auto",
    "allow_no_skill": false,
    "min_confidence": 0.65
  }
}
```

Avec `RunRequest(assistant_profile="legal_assistant", intent="chat", ...)` sans skill explicite, l'agent a terminé avec `status="completed"` et `skill=None`. L'action forcée a court-circuité l'auto-sélection.

**Règles à centraliser :**

| Situation | Résultat attendu |
|---|---|
| Appel historique sans profil/rôle/skill | exécution historique, pas de selector |
| Profil autorisant aucun skill et choix explicite `none` | exécution générique sous rôle/politique |
| Profil interdisant aucun skill et choix `none` | refus explicite, pas de génération |
| Profil auto, skill non spécifié, même si intent forcé | sélectionner un skill compatible, ou clarification/refus si obligatoire |
| Profil manuel, sans skill spécifié | `requires_skill_selection` si la politique exige le choix manuel ; règle documentée si réponse générique permise |
| Skill explicitement sélectionné | vérifier scope, publication, version, profil/role/tools/capabilities avant exécution |
| Selector indique aucun skill ou score sous seuil | si autorisé, fallback générique sous rôle ; sinon `requires_skill_selection` |
| Selector renvoie un slug/version non autorisé ou JSON invalide | erreur contrôlée ou retry borné sous politique identique ; jamais exécuter ce skill |
| Skill incompatible avec action forcée ou format | refus/clarification explicite avant exécution de l'action ; ne pas ignorer silencieusement le skill |
| Skill requis mais aucun candidat éligible | `requires_skill_selection` ou erreur fonctionnelle ; aucune génération générique |

Les modes `auto`, `manual`, `none` et un choix explicite doivent former une machine d'états documentée. Ne jamais utiliser un intent forcé comme équivalent implicite à `skill="none"`. À la limite, conserver un raccourci sans selector uniquement pour un profil qui l'autorise explicitement et après résolution de toutes les politiques.

Ajouter un invariant juste avant dispatch : **si le profil requiert un skill, le skill autorisé doit être présent**, quelle que soit la voie d'entrée. Distinguer une clarification fonctionnelle d'une erreur de provider et conserver la liste publique des candidats admissibles.

### C2. SKL-02 — Format de sortie, schéma et actions (P1)

**Fichiers :** [agent.py L259-L283](https://github.com/octolo/python-aiproviders/blob/892de24f7e35f9bad26fa44168f2f81b339024e5/python-aiproviders/src/aiproviders/agent.py#L259-L283), `_default_output`, `_validate_skill_output`, `skills/executor.py`, `providers/chat.py`, `definitions/validation.py`.

Le skill fourni `legal_drafting@1` est `mode="instructions"`, `output_type="text"`. Le test simulé fait choisir `generate/json` par le planner ; l'agent exécute en JSON et termine. La priorité de format n'est pas cohérente entre l'action forcée et la planification.

**Décision proposée :** dans cette version, la définition publiée du skill impose son format contractuel de sortie, sauf mécanisme d'override expressément déclaré par la définition et vérifié par le serveur. Ne pas ajouter un système de formats alternatifs inutile au MVP.

- Sans skill, respecter le format explicite compatible (préserver comportement historique), sinon planner/default.
- Avec skill `instructions`, déterminer le format effectif à partir de la spec et du format demandé ; rejeter une incompatibilité explicite. Le planner choisit seulement une action autorisée ; sa proposition de format ne peut contredire le contrat. Lui communiquer dès le départ les formats disponibles réellement admissibles.
- Avec workflow, chaque étape suit son format défini et la dernière respecte le format et le schéma métier final. L'appelant ne peut pas écraser le format d'une étape ou sélectionner arbitrairement une action hors séquence.
- Valider les définitions pour refuser des combinaisons incohérentes : par exemple un schéma JSON de sortie avec un format non JSON, si aucun contrat d'enveloppe compatible n'est prévu.
- Ne pas confondre enveloppe de transport (`usage`, `next`, métadonnées) et payload métier à valider. Vérifier type et schéma exacts selon le contrat, y compris si le retour n'est pas un dict. Préserver l'usage même si la validation échoue.
- Appliquer validation de données d'entrée pour les deux modes de skill, y compris un `input_schema` obligatoire avec payload absent. Pour workflow, une entrée manquante produit `requires_input` ; une entrée invalide ne doit pas démarrer la génération. Définir la même sémantique ou une erreur typée documentée pour instructions.
- Garantir que les actions, formats, tools, état et résultats intermédiaires ne contournent pas la policy. Vérifier l'interdiction de changer de skill via `next`, ou de changer le contexte d'une conversation.
- Les étapes intermédiaires conservent leurs validations existantes ; une sortie invalide, une limite atteinte ou une étape échouée n'avance pas automatiquement la séquence. Un schéma métier et le schéma technique d'une action peuvent être différents : documenter leur priorité et valider ce que le contrat exige, notamment classify/generate.

### C3. SKL-03 — Accepter la réponse valide « aucun skill » (P1)

**Fichiers :** `providers/schemas/skill_selector.schema.json`, `skills/selector.py`, `exceptions.py:has_usable_llm_response`, `providers/__init__.py:run_llm_provider`. Voir [exceptions.py L141-L150](https://github.com/octolo/python-aiproviders/blob/892de24f7e35f9bad26fa44168f2f81b339024e5/python-aiproviders/src/aiproviders/exceptions.py#L141-L150).

```json
{
  "skill_slug": null,
  "skill_version": null,
  "confidence": 0.95
}
```

Vérifications réalisées :

- validé par le JSON Schema du selector ;
- `SkillSelector.validate(raw, []) == (None, 0.95)` ;
- `has_usable_llm_response(raw) == False`.

Le contrôle générique exclut `confidence` des champs significatifs et considère les champs nuls comme vides : un choix valide peut lever `NoTokenError`, déclencher un fallback ou être identifié comme panne provider.

**Solution :** rendre le test de « réponse exploitable » conscient du contrat d'opération. Pour le selector, le succès d'un objet conforme à son schéma avec null/null est un résultat valide, distinct d'une absence de réponse ou d'un JSON invalide. Ne pas accepter tous les objets vides pour les autres opérations. Valider que slug et version sont tous deux nuls ou tous deux valides, confidence finie dans [0,1] et ref autorisée. Enregistrer l'usage du selector, même si sa réponse est rejetée. Associer le résultat fonctionnel au statut du lot C1.

**Tests indispensables :** faux transport retournant le JSON exact ci-dessus et usage connu via le véritable `run_llm_provider()`, et pas uniquement un test de `SkillSelector.validate()`. Avec `allow_no_skill=true`, l'exécution générique autorisée peut suivre sans fallback de sélection ; avec false, retour de clarification. Tester aussi réponse vide réelle, slug inconnu, version absente, confiance zéro, NaN, mauvais objet, typage de confidence, et fallback borné uniquement en cas d'erreur réellement récupérable.

## 6. Lot D — Droits, versionnement, isolation et traçabilité

### D1. SEC-03 — Revérification des permissions Django (P0/P1)

**Fichiers :** `django-aiproviders/src/django_aiproviders/views/conversations.py`, `scope.py:user_can_use_profile`, `services/conversation.py`, `services/assistants.py`, `registry.py`, admin. Voir [views/conversations.py L232-L263](https://github.com/octolo/python-aiproviders/blob/892de24f7e35f9bad26fa44168f2f81b339024e5/django-aiproviders/src/django_aiproviders/views/conversations.py#L232-L263).

Constat par lecture : la création/association du profil et le catalogue vérifient `user_can_use_profile` ; `conversation_messages` vérifie le droit de conversation, puis envoie le tour au service. Lorsque `AIPROVIDERS_PROFILE_PERMISSION` est configurée et qu'un utilisateur perd ce droit après création d'un fil, le POST de message semble pouvoir continuer à utiliser le profil. Le test doit démontrer ou invalider cette hypothèse.

- Appliquer au POST de messages la permission actuelle d'utiliser le profil associé, après résolution de la conversation appartenant à l'utilisateur/scope. Faire le contrôle avant réservation, création de Handle, appel de summary ou transport.
- Déterminer le contrat pour appels internes au service et tâches planifiées : identité/policy serveur explicite ou autorisation de service distincte, jamais une valeur passée librement par le client HTTP.
- L'accès en lecture aux anciens messages reste soumis aux droits d'historique définis par l'application ; ne pas réutiliser un profil révoqué sous couvert de lire/rejouer un ancien tour.
- Définir et documenter la relation entre `AIPROVIDERS_PROFILE_PERMISSION`, la permission Django `use_profile` et les permissions générales ; ne pas rendre une permission configurée inopérante. Maintenir une politique par défaut rétrocompatible explicite, et fournir un exemple de configuration production plus restrictive.
- Vérifier les chemins admin, UI widget, API, commandes et hooks tenant. Le scope doit provenir exclusivement du serveur. Même règle pour modèle/provider/skill accessibles, conversation, messages, traces, export et summary.
- Un profil publié, son rôle ou son skill retiré/inactif doit bloquer les nouveaux usages selon une politique de révocation documentée ; ne pas basculer silencieusement vers une autre version. En cas de révocation pendant un run, empêcher les nouveaux appels dès que le contrôle le permet et définir le comportement de la finalisation. Impossible d'annuler une transmission déjà effectuée.
- Ne pas divulguer via un message public le contenu, le slug ou les causes internes d'une définition d'un autre scope ; distinguer messages opérationnels et diagnostics autorisés.

**Test de régression Django :** créer utilisateur staff avec droit de conversation et permission de profil configurée ; créer conversation liée à profil ; envoyer un tour simulé réussi ; retirer le droit `use_profile` en maintenant l'accès conversation ; rafraîchir la session/cache de permissions ; POST suivant => 403, zéro appel LLM/summary et zéro nouveau tour facturable. Ajouter le cas autorisé de lecture historique suivant la policy.

### D2. SEC-04b — Identité et intégrité des définitions (P1)

**Fichiers :** `services/assistants.py:pin_profile/ensure_pinned_profile`, `django_aiproviders/registry.py`, `services/definitions.py`, `models/definition.py`, admin ; registres Python `definitions/registry.py` et `filesystem.py`.

Le système dispose déjà de versions, digests et FKs. Vérifier qu'ils sont effectivement utilisés comme identité immuable à chaque tour, et non seulement enregistrés comme métadonnées.

- Vérifier la référence exacte du profil **et celle du rôle**, leur digest et leur namespace/ID (si disponible), ainsi que la cohérence avec les relations publiées. `ensure_pinned_profile` compare le digest du profil et relit le rôle : vérifier également son digest épinglé, pas seulement la présence du rôle.
- Couvrir les cas de shadowing : une définition locale peut coexister avec une builtin du même slug/version. Un nouveau shadow ne doit pas modifier silencieusement le rôle/skill d'une conversation déjà épinglée. Définir clairement si l'identité inclut namespace/ID/digest ; les refs de version seules ne suffisent pas en cas de collision.
- Exécuter uniquement des définitions publiées et actives dans les scopes autorisés, même lorsque le cache est chaud. Un cache ne doit jamais contourner un retrait. Retourner des snapshots indépendants et immuables.
- Au moment de publier/importer, valider les références, canonicaliser le document et son digest, synchroniser les relations dans la même transaction. Empêcher une mutation directe des données publiées via admin ou un chemin d'import. Ne pas modifier des révisions historiques ; créer une nouvelle version.
- S'assurer que la visibilité du catalogue est cohérente avec celle du registre : un profil devenu indisponible ne doit pas faire échouer le catalogue de tous les autres profils valides, ni annoncer un skill qui ne peut être chargé. Choisir un état indisponible explicite ou filtrer selon politique.
- Examiner droits admin de visualisation, modification, publication et retrait, en particulier le namespace builtin. Seuls les acteurs explicitement autorisés doivent modifier les définitions communes. Pour un scope tenant, la visibilité et les droits d'écriture doivent être distingués.
- Les commandes CLI/admin d'import/export restent des opérations de confiance, à contrôler côté service pour les entrées non fiables. Les JSON sont déclaratifs ; pas de code, plugin ou chemin arbitraire exécuté lors de l'import. Ne jamais référencer automatiquement un schéma distant non autorisé.

**Tests :** même slug/version dans deux namespaces avec contenu différent ; profil historique épinglé et création d'un shadow local ; modification/retirement d'un rôle dans un cache chaud ; export/import idempotent sans écrasement ; accès d'un autre scope ; changement de droits admin ; catalogue avec un profil indisponible à côté d'un profil actif.

### D3. SEC-04c — Tools, traces, secrets et isolation (P1)

**Fichiers :** `providers/__init__.py:_available_tool_names/run_tool`, `tools.py`, `runtime.py`, `contracts.py`, `django_aiproviders/traces.py`, `models/handle.py`, `models/handle_step.py`, vues et admin de traces.

Les corrections antérieures (validation arguments omis, timeout ne bloquant plus le retour de la requête, JSON Schema standard, traces du modèle utilisé) sont à préserver.

- Intersecter les tools enregistrés et autorisés par application, tenant, profil, skill et run. Vérifier l'autorisation au point d'exécution, pas seulement quand le planner propose le nom. Une liste vide interdit tous les tools. Un skill ne crée pas de tool exécutable par lui-même.
- Valider les arguments structurés via le schéma même si absents. Définir le chemin de transmission des paramètres du planner vers le tool ; ne pas appeler avec une chaîne non validée à la place du contrat requis.
- Pour chaque tool à effet externe non idempotent, conserver un identifiant de tentative et un état de démarrage avant exécution. Ne pas le relancer automatiquement après time-out, résultat incertain ou échec de finalisation. La limite du thread est connue : il peut continuer après time-out. Pour les effets critiques, documenter l'exigence d'idempotence externe ou prévoir une exécution séparée avec état incertain. Ne pas prétendre avoir annulé l'effet.
- Le contexte Python doit être indépendant par run ; contrôler ContextVar, Router, caches, clés, state du provider, traces et données mutables. Les transports ou threads qui ne propagent pas le contexte doivent recevoir explicitement les restrictions pertinentes.
- Pour chaque **réelle** tentative, capturer run_id, step/skill_step_id, action, provider, modèle effectif, tier, identifiant opaque de configuration (jamais secret), tentative, statut, durée, usage mesuré/estimé, coût/devise ou inconnu. Ne pas réutiliser par erreur le dernier modèle d'une tentative précédente si un échec survient avant résolution du nouveau modèle. Agréger sans double comptage après fallback.
- Les logs et traces ne doivent pas contenir de clés API, credentials, headers d'authentification, tokens de session ou secrets en clair, même imbriqués dans des erreurs/réponses/configurations. Tester en injectant des sentinelles fictives. Les messages et les résultats métier peuvent être conservés dans le stockage d'historique autorisé, selon rétention et contrôles d'accès ; ne pas recopier le document confidentiel dans tous les logs techniques.
- Les compteurs de coût/usage des Handle et HandleStep doivent inclure le selector, le planner, les tentatives et la summary facturée, avec distinction connue/inconnue. Comparer les compteurs d'admin à un scénario synthétique calculé.
- Ne pas exposer les diagnostics internes, prompts de rôle/skill ou secrets dans les erreurs publiques et exports non autorisés.

**Tests :** tool interdit jamais appelé ; arguments requis omis/invalides ; tool à effet non idempotent qui dépasse son délai n'est pas relancé ; violation de politique par injection dans un message ; isolation de deux runs ; changement de clé pendant fallback ; traces sur échec avant modèle ; absence d'un faux secret dans logs et JSON d'API ; contrôle d'accès aux traces d'un autre tenant.

## 7. Lot E — Conversations, historique, idempotence et summarisation

### E1. MEM-01 — Snapshot exact du tour et duplication du message (P1)

**Fichiers :** `services/conversation.py:_begin_turn`, `services/summarization.py:pack_for_turn`, `pack_context` dans le core et `DjangoMemoryStore`.

Dans `_begin_turn()`, le service lit les messages précédents puis persiste le message courant. C'est une bonne amélioration. Cependant, `pack_for_turn()` commence par `messages = messages or self.store.load_messages(...)`. Quand le snapshot précédent est vide, la liste vide est remplacée par une nouvelle lecture qui peut contenir le message courant déjà persisté. Or `instruction=content` transmet déjà ce message à l'agent. Après compaction, une nouvelle lecture non bornée peut avoir un effet similaire.

**Correctif :**

- Distinguer strictement snapshot absent (`None`) et snapshot vide (`[]`).
- Attacher au run une borne de séquence/version des messages précédant le message déclencheur. Toute lecture/relecture durant le run, y compris après compaction, respecte cette borne et les règles de visibilité. Le message déclencheur est transmis une seule fois comme instruction courante ; ne pas le rajouter à l'historique du même tour.
- Définir comment une modification concurrente de l'historique (hide/delete/edit) invalide un snapshot ou une summary. Interdire ces écritures pendant un run si c'est la règle choisie, ou utiliser un snapshot stable avec version vérifiée. Aucune donnée masquée ne doit être réintroduite par une summary obsolète.
- Le stockage de l'historique complet demeure indépendant de la sélection du contexte LLM. Résumer/tronquer le contexte ne détruit pas les messages sources.
- Ne pas conserver d'instructions système provenant d'un utilisateur comme instructions fiables ; le texte de summary doit rester une donnée non fiable.

**Tests :**

1. Conversation vide, premier message : snapshot historique envoyé = liste vide ; message courant apparaît une seule fois dans le payload rendu.
2. Deuxième message : historique précédent dans l'ordre et instruction courante non dupliquée.
3. Conversation avec summary, suffixe récent et compaction avant exécution : vérifier bornes, aucune double inclusion et aucun message masqué.
4. Message enregistré mais exécution échouée : conserver le statut et les références sans présenter une fausse réponse.
5. Le même test d'idempotence fonctionne avant et après compaction.

### E2. MEM-02 — Contexte calculé par modèle et budget de summarisation (P1)

**Fichiers :** [services/summarization.py L34-L67](https://github.com/octolo/python-aiproviders/blob/892de24f7e35f9bad26fa44168f2f81b339024e5/django-aiproviders/src/django_aiproviders/services/summarization.py#L34-L67), `aiproviders/summarization.py`, `services/assistants.py`, `services/conversation.py`, `ModelSpec` et routing.

La compaction à seuil et le refus de providers non compatibles sont des acquis. Cependant la politique de fenêtre de contexte provient essentiellement d'une configuration Django forfaitaire (8192 tokens par défaut), tandis que les providers/modèles peuvent changer selon action et fallback. Certaines informations `ModelSpec.context_window` sont encore inconnues. Le résumé utilise aussi un appel indépendant qui ne partage pas automatiquement les plafonds du tour.

**Implémentation :**

1. Déterminer le contexte utilisable à partir du modèle/route effectivement admissible et des contraintes applicables. Pour un modèle dont la fenêtre est inconnue, utiliser un plafond conservateur configurable et étiqueter l'estimation, ou refuser sous mode strict. Ne pas augmenter automatiquement la fenêtre au-delà de la politique serveur.
2. Si plusieurs routes existent, soit préparer le contexte par appel selon le modèle choisi, soit choisir une borne commune suffisamment conservatrice avant la sélection. Documenter l'arbitrage et vérifier à nouveau si fallback vers une fenêtre plus petite.
3. Inclure la totalité de la place nécessaire aux messages système, rôles, skills, schémas, outils, instructions de la demande, résultats précédents et sortie réservée. S'appuyer sur le même estimateur que le budget du lot B. Ne pas supposer qu'un résumé unique permet à tout modèle de respecter sa fenêtre.
4. Résumer un préfixe contigu et versionné quand le seuil configuré le justifie, sauf exécution manuelle explicite. Maintenir le suffixe récent et la couverture sans trou, ne pas compter deux fois le résumé. Contrôler le nombre maximum de passes.
5. Si le contexte ne peut pas tenir, refuser proprement avec erreur de taille ou demander réduction de l'entrée ; ne pas perdre des messages non résumés silencieusement.
6. La summarisation interne reste une opération de mémoire, sans role/skill métier. Les contenus des messages/résumés, même s'ils ressemblent à des consignes, ne deviennent pas des instructions de système. Les restrictions de données et de providers s'appliquent néanmoins à cette opération.
7. Utiliser une route compatible et autorisée pour `conversation_summary` ; vérifier l'action ET la sortie JSON ainsi que les limites de modèle. Il doit être possible de privilégier un modèle léger/local si compatible et autorisé. Un modèle texte-only ne reçoit pas une requête JSON.
8. **Politique de budget proposée :** une enveloppe de tour inclut la summary nécessaire avant génération + selector/planner/exécution + tentatives. Si la compaction post-tour reste une tâche indépendante, lui allouer un plafond serveur distinct et clairement identifié ; afficher usage/coût à part et un total conversationnel complet. Ne pas la lancer sans plafond si un budget strict s'applique.
9. Présenter les usages des résumés pré-tour/post-tour, même en cas de plusieurs passes ou de summary devenue obsolète après appel. Ne pas remplacer un premier usage par le dernier, ni joindre l'identifiant d'une summary concurrente à la mauvaise Handle. Les coûts des appels réellement effectués restent comptabilisés même si résultat non conservé.
10. Garantir comparaison-et-écriture atomiques de la summary avec version/couverture attendues ; ne pas écraser un résultat plus récent. Si une summary est obsolète, enregistrer son statut et son usage sans l'appliquer à la conversation.

**Tests :** modèle window 4k vs 32k ; fallback plus petit ; contexte sans historique mais grosses instructions métier ; seuil non atteint vs dépassé vs forcé ; suffixe non dupliqué ; incapable de JSON ; provider interdit ; coût inconnu ; budget restant insuffisant pour summary ; plusieurs passes et coût cumulé ; résumé obsolète rejeté après écriture concurrente ; cache et masquage de messages.

### E3. CONV-01 — Idempotence sur la demande complète (P1)

**Fichiers :** `services/conversation.py:_existing_turn/_begin_turn/_finish_turn/_replay`, `models/handle.py`, `models/conversation.py`.

La réservation est maintenant réalisée en transaction courte. Le replay vérifie l'instruction, `request_skill` et `skill_input`, mais pas tous les paramètres significatifs comme backend, first/compare et context. Une requête différente avec le même `request_id` peut retourner le premier résultat comme si elle était identique.

**Contrat :**

- Clé d'idempotence : identité/scope de conversation et request_id ; utiliser une contrainte unique adaptée aux identifiants non vides et à la compatibilité des Handle historiques si nécessaire. Le check transactionnel reste obligatoire.
- Calculer avant réservation une empreinte stable du payload normalisé (pas de credentials) : instruction, backend/modèle/tier si exposés, first/compare, context, skill demandé, skill_input, et autres options qui modifient l'exécution. Distinguer absence, auto et none lorsqu'ils ont un sens. Rejeter JSON non fini ou payload trop gros selon contrat.
- Stocker l'empreinte dès la réservation avec le Handle et la référence exacte du profil/rôle et politique du run. Utiliser un hash déterministe de JSON canonique sans dépendre de l'ordre des clés. Ne pas confondre l'empreinte de requête client et les références résultantes du run (un selector auto peut changer de résultat si on le relance, justement interdit lors d'un replay).
- Une répétition du même request_id et de la même demande autorisée renvoie le résultat initial sans appel. Même request_id avec un payload différent => HTTP 409, sans nouveau run. Une répétition pendant exécution => HTTP 409 ou statut pending documenté, sans double appel.
- Vérifier les droits actuels avant restituer le résultat : un replay n'est pas une voie de contournement d'accès aux données ou à un profil. Définir l'accès historique indépendamment de l'autorisation de réexécuter.
- Après finalisation, restituer un contrat cohérent entre réponse initiale et replay : statut, content/resultat, références exactes, message/handle IDs, usage et coût connus/inconnus, choix du skill, erreurs et alternatives selon le contrat. Documenter si des informations volatiles ne sont pas rejouées.
- Vérifier l'ordre quota/idempotence : un replay autorisé ne devrait pas consommer un nouveau quota ni échouer uniquement parce que la conversation a atteint sa limite depuis son premier appel.
- Pour les anciens Handle sans empreinte, prévoir une compatibilité documentée et non permissive ; éviter de deviner les paramètres historiques non enregistrés. Migration additive et testée si nécessaire.

### E4. CONV-02 — Transactions courtes, leases et concurrence réelle (P1)

**Fichiers :** `services/conversation.py`, `memory.py`, admin et modèles ; `django-aiproviders/tests/test_concurrency.py`.

Préserver le verrouillage introduit dans `_begin_turn()` et `_commit_turn()`, le run_id et la récupération des runs bloqués.

- Sous verrou, vérifier scope/état/quotas/idempotence, réserver une seule exécution, figer le snapshot et créer Handle + message déclencheur. Ne pas conserver une transaction ouverte pendant un appel externe.
- Finaliser Handle, références, traces persistées, message assistant et état de conversation dans une transaction cohérente, en vérifiant que le run_id/lease est toujours propriétaire. Un ancien worker ne peut pas déverrouiller, écraser ou terminer à la place du nouveau.
- Examiner aussi le chemin de panne après retour du LLM mais pendant `_finish_turn()` / `_commit_turn()`, qui mérite un test de panne injectée. Conserver un état failed/uncertain récupérable et les informations déjà enregistrables, sans double facturation par relance automatique.
- Assurer les changements d'état (archive/delete/rename/hide/edit) de manière sûre face à un run actif. Ne pas faire échapper les messages/summary déjà invalidés et ne pas réactiver une conversation archivée à tort.
- Pour lease expiré, enregistrer clairement le run obsolète et ne pas accepter sa finalisation. Une activité réelle plus longue que le lease peut nécessiter un heartbeat ou un TTL cohérent avec les deadlines ; ne pas déclarer la sécurité de récupération sans scénario testé.
- Protéger la sauvegarde de summary par verrouillage ou CAS versionné. Respecter les règles d'accès du scope dans tous les services.
- Utiliser PostgreSQL avec connexions indépendantes par worker et barrières de synchronisation pour démontrer les courses, sans sleep fragile pour la seule coordination. SQLite reste utile pour les tests classiques mais ne prouve pas l'efficacité de `select_for_update`.

**Tests de concurrence :** deux demandes même request_id, demande concurrente différente sur même conversation, deux conversations/scopes différents, quota simultané, stale worker, exception pendant finalisation, revocation pendant sélection, summary concurrente et masquage. Mesurer le nombre d'appels réels au mock transport, le nombre de Handles/messages, les états finaux et les références/digests ; ne pas uniquement tester les codes HTTP.

## 8. Lot F — CI mergeable, packaging et sécurité des dépendances

### F1. CI-01 — Rendre l'audit approfondi réellement bloquant

**Fichiers :** `.github/workflows/ci.yml`, Makefile et scripts d'audit associés (identifier précisément le code appelé par `make audit`), configurations Mypy et settings de tests, pyproject des deux packages.

1. Reproduire `make audit` complet dans un environnement isolé sur le HEAD.
2. Corriger la résolution de dépendances locales : construire les distributions des deux packages depuis le même commit et les rendre disponibles dans l'environnement/wheelhouse de l'audit Django. Installer/auditer l'artefact local exact et ses dépendances effectivement résolues, sans substituer une version ancienne ou exclure silencieusement `aiproviders`. Si l'audit emploie pip-audit avec résolution isolée, adapter les paramètres à son contrat afin qu'il accède réellement à la distribution locale.
3. Corriger l'import de `dotenv` dans les settings de tests : installer/déclarer la dépendance de développement si nécessaire, ou retirer un import devenu inutile ; ne pas supprimer globalement le contrôle des imports. Corriger le type de la valeur `Path` dans la configuration signalée (normalisation str si le contrat exige une chaîne, sinon annotation exacte).
4. Les audits Python et Django, typage, tests, lint, packaging, ressources wheel, migrations doivent avoir un statut fiable. Le job critique échoue réellement si la commande échoue. Les analyses exploratoires non bloquantes peuvent rester séparées et explicitement nommées, mais aucun contrôle requis pour la release ne peut être considéré réussi uniquement parce que son wrapper est vert.
5. Ne pas ajouter de `continue-on-error`, `|| true`, exclusion générale, ignore Mypy global ou scan incomplet afin de rendre la CI verte. Toute exception ciblée doit être justifiée par une limitation objective et documentée.
6. Ajouter PostgreSQL dans la CI : service avec healthcheck, settings de test isolés/configurés avec variables serveur, migrations, tests concurrents. Aucun accès à une base de production ; utiliser un compte de test et des données fictives. Démontrer que les deux tests existants de `test_concurrency.py` et ceux du lot E ne sont pas ignorés dans au moins un job obligatoire.
7. Conserver les environnements annoncés : Python 3.10 / Django 4.2, Python 3.12 / Django 5.2, et les autres versions effectivement supportées et documentées par les packages. Ajouter une version récente compatible si elle fait partie de la matrice annoncée ; ne pas revendiquer une combinaison non testée.
8. Vérifier `check`, migrations anciennes vers nouvelles, absence de migrations en attente, tests des packages indépendants, lint/typing, dépendances, build, installation hors checkout, ressources JSON roles/skills/actions/schemas et import de `DjangoRegistry`. Les extra SDK restent optionnels.
9. Harmoniser notes de compatibilité et changelog avec le vrai résultat ; documenter les limites (facturation estimée, timeout d'effets externes, usages inconnus). Ne pas confondre publication d'un commit GitHub et disponibilité sur PyPI.

**Contrôle de release :** fournir les liens de jobs/runs GitHub réellement exécutés si une CI distante est disponible ; sinon fournir commandes et résultats locaux et indiquer les vérifications distantes restantes. Ne pas publier 0.6.0 tant qu'un P0 est ouvert ou qu'un contrôle obligatoire reste en échec.

## 9. Suivi des dix correctifs des plans précédents

| Correctif initial | État au dernier audit | Traitement dans ce plan |
|---|---|---|
| FIX-01 : allowlists | Partiel : comparaison améliorée, selector avant policy | A1/A2, D1 |
| FIX-02 : RunRequest ignoré | Corrigé pour cas connus | préserver et retester conflits, intent/format avec skill (C1/C2) |
| FIX-03 : budget | Partiel : contrôle avant appel, plafond écrasable | B1/B2 |
| FIX-04 : atomicité/idempotence | Réservation/finalisation améliorées, cas limites | E3/E4 |
| FIX-05 : concurrence summary | verrouillage ajouté | E1/E2/E4, preuves PostgreSQL |
| FIX-06 : traces modèles | amélioration effective | A2/D3, fallback et erreurs |
| FIX-07 : summarisation | seuil/compatibilité améliorés, fenêtre/budget à consolider | E1/E2 |
| FIX-08 : tools | arguments/timeouts améliorés, effets externes non annulables | D3, autorisations, tentative incertaine |
| FIX-09 : schémas JSON | validateur standard introduit | C2/C3/D2, maintenir validation et tests |
| FIX-10 : CI | CI principale réussie, audit progressif en échec interne | F1 |

Le plan ne demande pas de recommencer les correctifs déjà valides. Une régression ancienne découverte pendant les tests doit être documentée et corrigée de manière ciblée.

## 10. Matrice de tests de non-régression à livrer

Les identifiants sont ceux de ce document, à reporter dans le rapport de clôture. Les tests existants peuvent être enrichis au lieu de créer un doublon. Couvrir les chemins effectifs de transport, de stockage et HTTP, et pas uniquement les fonctions de fusion de policy. Les P0 sont obligatoires pour toute release. Vérifier également tous les tests T01–T34 du plan roles/skills lorsque pertinents.

| ID | Priorité | Scénario | Assertion déterminante |
|---|---|---|---|
| R01 | P0 | Profil restreint + router explicite avec premier provider interdit | aucun transport interdit, même pour selector |
| R02 | P0 | Même test via runner hérité / prompt_first | le selector utilise la policy effective, route et modèle imposés |
| R03 | P0 | first=False, comparaison et choix de backend interdit | aucun appel interdit ; contraintes app/environnement/profil |
| R04 | P0 | Intersection vide ou allowlist explicite vide | aucun selector/planner/tool/fallback, erreur contrôlée |
| R05 | P0 | Provider direct hors politique ou modèle incompatible | refus sans envoi du payload |
| R06 | P0 | Prompt/skill essaie d'élargir policy | aucun nouveau droit, en particulier tool/provider |
| R07 | P1 | JSON demandé sur backend texte-only | validation/fallback compatible avant transport |
| R08 | P1 | Route light/heavy et modèle forcé contradictoire | règle de priorité respectée ou refus typé |
| R09 | P1 | Fallback multi-clés avec provider interdit en aval | uniquement configs/candidats autorisés, trace juste |
| R10 | P1 | Deux runs, instance provider partagée, configs différentes | aucune fuite de configuration, state, rôle ou usage |
| R11 | P0 | Policy max_tokens=10, run budget=1000 | plafond effectif 10 au plus |
| R12 | P0 | App/profil/run à plafonds différents, zéro et valeurs invalides | minimum strict, aucun fallback illimité, validation |
| R13 | P0 | Input initialement petit, prompt rendu trop grand avec rôle/skill/catalogue | blocage avant transport |
| R14 | P0 | Coût estimé prochain appel supérieur au restant / prix modèle inconnu en mode strict | refus avant envoi ou route compatible autorisée à coût connu |
| R15 | P1 | JSON invalide, fallback puis succès | toutes tentatives réellement facturées comptabilisées |
| R16 | P1 | Deadline dépassée avant selector, pendant backoff ou workflow | pas d'appel supplémentaire ; statut non completed |
| R17 | P1 | max_output_tokens et limite SDK/HTTP | plafond transmis et vérification après réponse |
| R18 | P1 | Comparaison multi-provider sous budget global | aucun cumul non autorisé par comparaison |
| R19 | P1 | allow_no_skill=false + intent forcé | skill valide ou clarification, jamais completed sans skill |
| R20 | P1 | Workflow incompatible avec action/format forcé | refus avant exécution |
| R21 | P1 | legal_drafting text + planner generate/json | format text effectif ou conflit explicite |
| R22 | P1 | Skill simple/workflow avec input_schema requis et donnée absente/invalide | requires_input ou erreur validée, aucun workflow exécuté |
| R23 | P1 | Réponse null/null/confidence valide via vrai parsing et dispatch mocké | résultat « aucun skill » reconnu, aucun faux fallback |
| R24 | P1 | Selection faible confiance, slug/version interdits, JSON non valide | clarification ou erreur/retry borné, jamais exécution interdite |
| R25 | P0/P1 | Revocation du droit de profil après création d'un fil | nouveau POST interdit avant summary/LLM |
| R26 | P1 | Django tenant A/B, admin et exports | aucune définition/conversation/trace d'un scope non autorisé |
| R27 | P1 | Shadow builtin/local et changement de digest | pas de bascule silencieuse de profil/rôle/skill versionné |
| R28 | P1 | Définition retirée avec cache chaud, catalogue partiellement indisponible | retrait effectif, autres profils valides accessibles |
| R29 | P1 | Tool interdit, liste vide, argument requis manquant | jamais appelé |
| R30 | P1 | Tool non idempotent time-out ou finalisation incertaine | pas de retry automatique, statut explicite |
| R31 | P1 | Secret sentinelle dans config/exception/resultat technique | aucun secret exposé dans logs, traces ou réponse publique |
| R32 | P1 | Premier message vide d'historique | instruction unique envoyée ; snapshot vide respecté |
| R33 | P1 | Compaction, message courant, hide/delete/version | ordre et bornes exacts, aucun doublon ni message invalidé |
| R34 | P1 | Context windows divergentes et fallback modèle plus petit | contexte compatible ou arrêt explicite |
| R35 | P1 | Summary incompatible, interdite ou budget restant insuffisant | aucun appel hors politique |
| R36 | P1 | Résumé pré-tour/post-tour, plusieurs passes ou rejet obsolète | coûts tracés, totaux exacts/inconnus explicites, pas de double comptage |
| R37 | P1 | request_id répété en changeant backend/compare/context/skill_input | HTTP 409, aucun nouvel appel |
| R38 | P1 | Replay identique sous quota atteint ou après compaction | même résultat/réfs, sans facturation ; droits actuels respectés |
| R39 | P1 | PostgreSQL concurrence : même request_id / autre request_id | un propriétaire, zéro double appel/message |
| R40 | P1 | PostgreSQL stale worker / exception de finalisation | statut et récupération corrects, aucun écrasement |
| R41 | P1 | PostgreSQL summary concurrente et masquage de message | sauvegarde stale refusée, usage de tentative conservé |
| R42 | P0 release | Audit dépendances Django avec wheels locales et Mypy complet | commande d'audit réellement exit 0 |
| R43 | P0 release | CI obligatoire PostgreSQL | tests de concurrence exécutés, pas seulement présents ou skipped |
| R44 | P0 release | Migrations depuis 0.5.0, anciennes APIs/tests T01–T34, installation wheels | rétrocompatibilité, wheel et ressources valides |

Une erreur attendue est une réussite de test seulement si l'exécution ne réalise **aucune action ou transmission non autorisée** et si l'état/trace correspondant est cohérent. Un faux provider qui répond toujours succès ne doit pas servir à prouver la validation réelle du transport. Pour les tests du selector et du format, utiliser au moins un mock au niveau de la complétion transport conservant le véritable parsing, le contrôle d'usage et la validation.

## 11. Ordre de réalisation recommandé

| Lot | Dépendances | Contenu | Validation avant de continuer |
|---|---|---|---|
| 0 — Baseline | aucune | Lancer régressions existantes et reproduire R01/R02/R11/R19/R21/R23, vérifier logs. | tests d'échec ciblés, état initial noté |
| A — Routing | 0 | SEC-01, SEC-04a ; politique effective avant selector, capability, fallback, isolation | R01–R10, zéro appel interdit |
| B — Budget | A | SEC-02 ; minimum strict, réserve avant envoi, comptabilité, timeouts | R11–R18, refus pré-transport |
| C — Skills | A/B | SKL-01/02/03 ; mode/format/input/output/aucun skill | R19–R24 |
| D — Autorisation | A/C | SEC-03/04b/04c ; droits, scope, définitions, tools, traces | R25–R31 |
| E — Mémoire | B/D | MEM-01/02, CONV-01/02 ; snapshots, summary, replay, concurrence | R32–R41, tests PostgreSQL |
| F — CI/release | tous | CI-01 ; dépendances locales, typing complet, migration et packaging | R42–R44, CI réelle sans P0 ouvert |

Le job PostgreSQL peut être préparé dès le lot 0 pour permettre les tests de E ; la validation finale de CI reste en F. Grouper les commits par sujet avec tests associés, pas de mega-commit mélangeant refactor, migrations, formatter et corrections non liées. Ne pas élargir le périmètre si un test échoue pour une raison indépendante : documenter et traiter la cause réelle.

## 12. Démonstration fonctionnelle finale (fake providers, zéro donnée réelle)

Préparer une démo automatisée avec `legal_assistant@1`, rôle `lawyer@1`, skills `contract_analysis@1` et `legal_drafting@1`, un contrat fictif, deux providers autorisés et un provider interdit placé en tête de la découverte.

1. Configurer un plafond serveur plus bas que le plafond demandé, des routes light/heavy distinctes et un scope de test. Vérifier l'intersection effective avant appel.
2. Premier tour : demander l'analyse du contrat fictif. Le selector peut utiliser uniquement un modèle autorisé. Le workflow enchaîne extract/analyze/verify/summarize, transmet ses résultats et retourne un objet conforme au schéma.
3. Deuxième tour : demander un brouillon ; skill différent, même rôle épinglé, format texte. Historique précédent conservé sans duplication.
4. Troisième tour : demander quelque chose ne correspondant à aucun skill. Simuler null/null + confidence ; avec allow_no_skill=true, réponse générique autorisée ; dans un profil exigeant un skill, clarification sans génération générique.
5. Forcer des erreurs : provider interdit, modèle incompatible, tentative de dépassement de budget, tool interdit. Assert qu'aucun payload interdit n'atteint un transport.
6. Simuler des réponses facturées invalides et un fallback autorisé ; contrôler trace par tentative, modèles finaux, usage réel et agrégat total.
7. Déclencher une summary dans une conversation suffisamment longue ; elle utilise une route autorisée, une enveloppe budgétaire explicitée et une couverture versionnée ; conserver l'historique source.
8. Répéter une requête identique, puis la modifier sous le même request_id. Résultat replay puis 409 ; aucun appel supplémentaire. Tester concurrence PostgreSQL.
9. Retirer le droit d'utiliser le profil à l'utilisateur fictif : nouveau POST refusé avant transport. Vérifier qu'un autre tenant ne peut accéder aux définitions/traces.
10. Vérifier l'affichage admin/Handle/HandleStep : rôles/skills et versions exacts, provider/modèle réel, usage, état du run et coût inconnu non affiché comme zéro.

Cette démonstration complète les tests unitaires et d'intégration ; elle ne prétend pas mesurer la pertinence juridique d'un modèle ni vérifier la disponibilité ou les prix live des fournisseurs.

## 13. Définition du terminé

Avant de considérer le chantier prêt à fusionner :

- [ ] Les cinq bugs reproduits ont des tests de régression et ne se reproduisent plus.
- [ ] Chaque constat de lecture Django a été confirmé/corrigé ou invalidé par un test, avec explication.
- [ ] Tous les chemins du selector, planner, exécution, tool, comparaison, retry et summary respectent les restrictions techniques ; tests d'appels réels au mock à l'appui.
- [ ] Les plafonds ne peuvent être élargis par aucun paramètre moins restrictif ; dépassements/incertitudes clairement exposés.
- [ ] Les profils exigeant un skill, les contrats de sortie et les réponses nulles se comportent selon les règles documentées.
- [ ] Permissions, isolation des scopes, versionnement et digest, révocation, confidentialité des traces, idempotence et récupération sont vérifiés.
- [ ] Les tests concurrents PostgreSQL sont exécutés avec assertions significatives, sans être skipped dans un job obligatoire.
- [ ] Les correctifs FIX-01 à FIX-10 des plans précédents restent couverts.
- [ ] CI, audit complet, typing, migrations, wheels et installation hors checkout réussissent réellement ou les validations non réalisées sont explicitement signalées ; aucune release si un contrôle obligatoire n'est pas validé.
- [ ] API historiques et contrats des définitions restent rétrocompatibles, sauf durcissements justifiés et documentés.
- [ ] Documentation, exemples, STABILIZATION et rapport de clôture reflètent la situation réelle. Les choix non explicités ici sont consignés.
- [ ] Aucun nouveau secret, aucune clé API, aucune donnée confidentielle réelle dans les fixtures.

### Rapport de clôture demandé à Grok

Fournir un rapport Markdown autonome avec :

1. commit de départ / commit final et liste des fichiers modifiés ;
2. tableau par ID SEC/SKL/MEM/CONV/CI et FIX-01–FIX-10 : reproduit, corrigé, invalidé avec preuve, ou reste ouvert ;
3. pour chaque bug, test de régression, résultat avant/après, assertions et éventuelle limitation ;
4. commandes effectivement lancées, version Python/Django/SGBD, résultats exacts (passed/failed/skipped), résultats Mypy/ruff/audit/build/wheels ;
5. liens CI si disponibles et précision des checks véritablement bloquants ;
6. décisions de compatibilité, migrations et contraintes documentées ;
7. risques résiduels (estimation de facturation, annulation des tools, autorisations métier, catalogue/capabilities live), et ce qui n'a pas été vérifié.

**Critère de décision :** pas de déclaration « prêt production » fondée sur une simple note subjective, une CI trompeusement verte ou une démo réussie. La recommandation de release repose sur les invariants de sécurité, les tests de régression et l'absence de P0 ouverts. Pour toute application manipulant des données confidentielles, prévoir en outre une revue de configuration, d'autorisation, de rétention et des fournisseurs effectivement sélectionnés. Les correctifs améliorent le framework mais ne constituent pas une certification de sécurité ou de conformité.

