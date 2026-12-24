# Plan d'amélioration de python-aiproviders

**Statut :** proposition de feuille de route technique  
**Dépôt :** [octolo/python-aiproviders](https://github.com/octolo/python-aiproviders)  
**Référence auditée :** [commit f3824c0 — version 0.2.0](https://github.com/octolo/python-aiproviders/commit/f3824c0d634bed9befab7bd124d0d3b8989595ee)  
**Date :** 24 décembre 2026  
**Périmètre :** `python-aiproviders`, `django-aiproviders`, CLI, intégration ProviderKit, tests et CI.

Ce document est un plan de travail, pas une implémentation. Les versions proposées sont indicatives. Les noms de classes, champs et méthodes des sections « architecture cible » désignent des interfaces à concevoir, pas des API existantes. Vérifier la branche courante avant chaque changement : certains problèmes peuvent avoir été corrigés depuis le commit audité.

## 1. Vision et principes

Faire d'AIProviders une couche d'infrastructure IA légère et fiable pour Python et Django :

- conserver ProviderKit comme socle de découverte, configuration et services ;
- dissocier la communication avec les modèles de l'orchestration agentique ;
- permettre de choisir un provider et un modèle différents à chaque étape, selon les capacités, les contraintes métier et la politique de routage ;
- garder les actions déclaratives et les formats/schémas JSON ;
- conserver intégralement l'historique conversationnel dans Django, indépendamment du contexte réellement envoyé aux LLM ;
- maintenir une interface Python simple, utilisable hors Django ;
- isoler chaque exécution, améliorer la robustesse, l'observabilité et la maîtrise des coûts ;
- privilégier des migrations incrémentales et rétrocompatibles avant d'ajouter de nouveaux backends.

**À conserver :** l'autodécouverte ProviderKit, les mixins de transport compatibles OpenAI, les ressources JSON, les dépendances lourdes optionnelles, les modèles virtuels Django, le fallback par appel et les tiers `light`, `balanced`, `heavy`.

### Priorités

| Priorité | Signification |
|---|---|
| P0 | Correctif fonctionnel ou risque de confidentialité/intégrité à traiter avant une mise en production concernée |
| P1 | Fiabilité et architecture à consolider rapidement |
| P2 | Extension ou amélioration progressive |

Les identifiants ci-dessous peuvent être utilisés tels quels pour créer les issues et pour suivre les critères d'acceptation.

## 2. Inventaire des correctifs issus de l'audit

Les reproductions locales d'origine ont utilisé des réponses simulées et un substitut minimal à ProviderKit ; aucune API payante n'a été appelée. Les autres points proviennent de la lecture des sources ou de la CI.

### 2.1 Cœur Python : correctifs fonctionnels

| ID | Priorité | Problème audité | Correctif attendu |
|---|---|---|---|
| CORE-01 | P0 | `providers/__init__.py` et `chat.py` : schémas JSON mis en cache et copiés superficiellement ; mutation des enums imbriqués visible entre instances (reproduit). | Copier en profondeur les ressources mutables à la frontière publique ; vérifier aussi les formats et templates. Séparer cache immuable et schéma par appel. |
| CORE-02 | P0 | `chat.py:_parse_content` : une sortie non JSON devient un dictionnaire texte et peut être acceptée. JSON syntaxiquement valide ≠ conforme au schéma (reproduit). | Introduire un validateur local de la sortie structurée ; distinguer erreur de parsing et erreur de validation ; ne plus présenter une sortie non conforme comme un succès JSON. Pour les backends sans schéma natif, fournir le contrat dans le prompt. |
| CORE-03 | P0 | `providers/__init__.py:prompt` choisit `text` par défaut avec un intent forcé ; `chat.py:_classify` attend une clé structurée `classify` (reproduit). | Définir les formats internes requis et les formats publics par action ; planner et classify utilisent un contrat JSON interne. Corriger aussi la CLI qui force son propre défaut texte. Convertir explicitement la sortie pour la présentation, sans casser la classification. |
| CORE-04 | P0 | Le planner n'effectue pas de validation exhaustive de `intent`, `format`, `confidence` ; une intention inconnue peut mener à un fichier inexistant (reproduit). | Valider choix, types et intervalle de confiance ; fallback déterministe sur une action autorisée pour une confiance valide mais basse ; erreur/retry borné pour plan invalide. Ne pas traiter une réponse mal formée comme confiance 1.0. |
| CORE-05 | P1 | `_classify` construit un enum à partir des labels, mais le rendu du template n'est pas garanti d'inclure les labels par défaut ; kwargs de l'agent/CLI insuffisamment homogènes. | Passer explicitement les labels normalisés au rendu ; valider qu'ils sont non vides et distincts ; exposer une voie documentée pour classifier selon des labels métier. |
| CORE-06 | P0 | `_render_messages` remplace les variables puis nettoie les placeholders sur le texte déjà rendu : un contenu utilisateur comme une instruction de template `{{customer}}` peut être supprimé ou altéré (reproduit). | Parser les placeholders du template d'origine en un seul passage ; ne jamais interpréter les valeurs injectées comme du template ; traiter les variables absentes avant interpolation. Préserver littéralement le texte utilisateur et les sauts de ligne. |
| CORE-07 | P1 | Contrat `models` ambigu : propriété de liste dans `AIProviderBase`, dictionnaire de tiers dans les classes concrètes. Mypy le signale. | Introduire `model_tiers` et garder `get_models()`/propriété de découverte cohérente ; adapter tous les providers, tests, documentation et administration. Prévoir une transition documentée pour les lecteurs de l'ancien dictionnaire. |
| CORE-08 | P1 | Tiers du provider Llama non reliés au fichier GGUF réellement chargé ; formats non planner/classify forcés à text (reproduit pour le JSON). | À court terme, déclarer les limites réellement supportées et refuser explicitement un format non pris en charge ; à terme sélectionner le bon GGUF via `ModelSpec` et valider sa présence. Ne pas annoncer un modèle que le moteur n'utilise pas. |
| CORE-09 | P1 | Les tools enregistrés ne figurent pas dans `available_intents` envoyé au planner (reproduit). | Déclarer les outils autorisés pour la requête avec nom, description et schéma de paramètres. Validation avant exécution ; distinguer tool et action LLM. Voir AGENT-04. |
| CORE-10 | P1 | `_memory.history` enregistre les étapes, mais `state` reste inexploité et les résultats antérieurs ne sont pas transmis aux étapes suivantes (reproduit). | Isoler l'état d'exécution et le rendre accessible au planner/executeur selon un budget. Définir le contrat de continuation `next` et de résultat intermédiaire. Voir AGENT-02. |
| CORE-11 | P0 | `_memory`, `_usage`, `_active_tier` et `_llm_runner` sont mutables sur une instance ; deux appels concurrents réutilisant cette instance peuvent s'interférer. Tiers croisés reproduits avec deux threads. Cela ne démontre pas un partage effectif des instances dans Django aujourd'hui. | Immédiatement documenter la non-réentrance et éviter le partage d'instances en exécution ; supprimer progressivement cet état du provider au profit de paramètres explicites et d'un contexte par exécution. Ne pas utiliser un verrou global comme architecture finale. |
| CORE-12 | P1 | `prompt` s'arrête sur absence de `next` ou lève une erreur à la limite des étapes ; `status` et `next` ne forment pas un contrat uniforme, certains schémas n'ont pas `next`. | Séparer statut/continuation du contenu public ; valider les instructions suivantes ; distinguer succès, épuisement du budget et erreurs, conserver les traces partielles. Une action directe peut rester mono-étape par défaut, avec un mode chaîné explicite. |

### 2.2 Routage, fallback, modèles et coûts

| ID | Priorité | Problème audité | Correctif attendu |
|---|---|---|---|
| ROUTE-01 | P0 | `fallback.py:_CallFallback` intercepte toutes les exceptions et peut renvoyer une erreur `NoTokenError` même pour une erreur de programmation ou d'entrée. | N'essayer un autre fournisseur que pour les erreurs classées comme récupérables et autorisées par la politique ; conserver cause et tentatives ; ne pas masquer les bugs. |
| ROUTE-02 | P0 | Fallback potentiellement inter-fournisseur sans politique explicite de souveraineté, confidentialité ou résidence des données. | Définir une liste d'autorisation par application, conversation et/ou exécution ; intersection des contraintes ; exclure les candidats incompatibles, y compris pour la summarisation. Un refus par politique ne doit jamais provoquer un élargissement silencieux. |
| ROUTE-03 | P1 | Absence de budget global configurable de durée/tokens/coût et de détection de répétition ; chaque appel peut relancer toute la liste. | Ajouter deadline monotone, plafond d'étapes et de tentatives, estimation puis suivi des tokens, limite de sortie et arrêt anti-boucle ; temporisation bornée et jitter uniquement pour erreurs réseau transitoires. Circuit breaker/cooldown optionnel après mesure. |
| ROUTE-04 | P1 | Fallback installe temporairement `_llm_runner`, réinitialise `_usage`, écrit le cache privé ProviderKit et agrège par provider plutôt que par chronologie. | Faire du fallback un composant du router ; stocker les tentatives et usages dans le contexte d'exécution ; enregistrer dans l'ordre réel, sans mutation du cache privé du provider. Encapsuler l'adaptation ProviderKit avec une interface publique ou une transition. |
| ROUTE-05 | P1 | Les sorties structurées et autres fonctions proposées varient selon le modèle ; la compatibilité n'est pas garantie par un simple tier. | Déclarer les capacités au niveau du couple provider/modèle (JSON natif, JSON validable localement, vision, streaming, tools, fenêtre contextuelle, etc.) ; ne jamais assimiler un format text à du JSON validé. |
| ROUTE-06 | P1 | Sélection des modèles et inventaire API : appels de listing potentiellement répétés en cas d'échec, sélection d'un modèle indisponible ou inadapté ; pas d'expiration claire du cache. | Distinguer catalogue configuré, catalogue découvert et disponibilité vérifiée ; cache TTL par configuration/provider ; listes d'erreur isolées ; éviter un double listing dans `model_for` ; ne pas confondre modèles de chat, embeddings et audio. |
| ROUTE-07 | P1 | Les implémentations cloud déclarent actuellement `total_cost: 0.0`, ce qui ne correspond pas à un coût réel. La trace indique parfois le modèle par défaut et non le modèle exécuté. | Coût inconnu = `None` (ou statut explicite), local = politique de calcul documentée ; ajouter tarification versionnée, devise, estimation/réel, tokens par modèle et tentatives, y compris le planner et la summarisation. |
| ROUTE-08 | P1 | `MODEL_LIGHT/BALANCED/HEAVY` : les overrides d'environnement sont testés, mais les clés des tiers ne sont pas déclarées dans les `config_keys` des providers ; ProviderKit 1.1.4 filtre les valeurs passées à `configure()`. | Vérifier le contrat réel et déclarer les options facultatives via une interface explicite sans les rendre artificiellement obligatoires pour la disponibilité. Ajouter des tests de configuration en mémoire, via environnement et Django. |
| ROUTE-09 | P0 | Bedrock utilise `os.environ.setdefault("AWS_BEARER_TOKEN_BEDROCK", api_key)` : deux configurations distinctes peuvent réutiliser la première valeur de processus (reproduit avec clés fictives). | Éviter la mutation implicite de l'environnement global ; vérifier les mécanismes SDK supportés pour une configuration isolée, ou imposer et documenter une seule identité bearer par processus si nécessaire. Définir le comportement des clients mis en cache lors d'un changement d'identité. Ne jamais journaliser de secrets. |

### 2.3 Django : administration, API et confidentialité

| ID | Priorité | Problème audité | Correctif attendu |
|---|---|---|---|
| DJ-01 | P0 | `views/prompt.py:_get_prompt_params` accepte des types inattendus : tableau JSON, `q` numérique, backend booléen ; exceptions reproduites. | Exiger un objet JSON et valider chaque champ ; refuser JSON invalide, tailles excessives et types non conformes avec une réponse HTTP 400 structurée. Valider aussi les entrées historiques et contextes GET pendant transition. |
| DJ-02 | P0 | GET avec prompt déclenche appel potentiellement payant et écriture de trace. | GET = lecture/affichage uniquement ; POST avec CSRF = création d'un message, d'une exécution ou d'un résumé ; déprécier le GET historique avec documentation de migration afin d'éviter appels sur refresh, cache ou préchargement. |
| DJ-03 | P1 | `admin/provider.py:model_view` lit `model_name` mais le transmet seulement à la trace, pas à l'appel modèle. | Connecter le champ à une sélection explicite et validée via le router, ou le rendre informatif jusqu'à disponibilité de cette API ; tracer le modèle réellement utilisé. |
| DJ-04 | P1 | `views/prompt.py:_extract_content_and_usage` peut ignorer usage du dictionnaire direct quand le contenu est trouvé avant sa lecture (reproduit). | Consommer le résultat typé et son usage sans relecture indirecte du cache de service ; compatibilité normalisée pour ancien format. Régression sur plusieurs structures de réponse. |
| DJ-05 | P0 | `traces.py` et `Handle` stockent instruction, conversation, context et réponse ; le widget transmet par défaut le contenu de nombreux champs. Trace potentiellement sensible et volumineuse. | Politique explicite de données, allowlist des champs widget, options d'exclusion et rédaction côté serveur ; limiter contexte/trace, durée de conservation, accès et export ; ne jamais collecter de secrets. Préserver les échappements HTML existants. |
| DJ-06 | P0 | Les vues vérifient le statut staff mais ne distinguent pas les permissions d'accès à une conversation, l'appel IA ou les outils. | Permissions spécifiques et contrôles d'objet/scope sur toutes les opérations. Ne pas considérer un ID opaque ou un rôle staff comme un contrôle d'accès suffisant. |
| DJ-07 | P1 | Pas d'entité conversationnelle persistante : historique géré par le client dans le widget et dupliqué dans les traces. Le client passe `first=True` seulement au premier message puis peut déclencher plusieurs providers au suivant. | Créer Conversation/Message/Summary, ne plus faire confiance à l'historique fourni par le client pour une conversation persistante ; mode router unique par défaut sur chaque tour, mode comparaison explicite et autorisé. Voir section 4. |
| DJ-08 | P1 | Le widget et les traces n'identifient pas explicitement les tentatives de conversation concurrentes, les requêtes répétées ou les résumés ; perte de l'historique si fermeture du widget. | Support idempotence, statut de réponse, reprise d'une conversation, distinction messages visibles et traces techniques ; afficher et gérer les échecs sans envoyer de message assistant vide comme un succès. |

### 2.4 Qualité et CI

| ID | Priorité | Constat | Correctif attendu |
|---|---|---|---|
| CI-01 | P1 | Le workflow [Tests](https://github.com/octolo/python-aiproviders/actions/runs/51454550521) affiche 44 tests Python et 9 Django réussis, avec build et installation des wheels réussis. | Conserver ces garanties ; ajouter des tests de régression pour chaque P0 et des tests de contrat communs à tous les backends. |
| CI-02 | P1 | Les [logs d'audit progressif](https://github.com/octolo/python-aiproviders/actions/runs/51454550521/job/159004182161) indiquent 50 erreurs Mypy Python, Ruff format, Xenon, Vulture et audit Django ; le job reste vert grâce aux contrôles non bloquants. | Réduire la dette par lots ; séparer dépendances non typées/optionnelles des vrais conflits de types ; publier un baseline temporaire et bloquer les nouvelles erreurs puis durcir les seuils. Ne pas utiliser des suppressions globales pour rendre les résultats artificiellement verts. |
| CI-03 | P1 | Matrice principale Python 3.12 / Django 5.2 uniquement ; métadonnées annoncent Python >=3.10, Django >=4.2 (classifiers incluent aussi 3.2–4.1). | Aligner classifiers et dépendances ; tester les combinaisons Python/Django officiellement supportées, notamment versions minimales et maximales revendiquées ; déclarer une politique de compatibilité. |
| CI-04 | P1 | Couverture insuffisante des cas pathologiques, notamment schemas, concurrence, coûts, isolation des conversations. | Tests unitaires déterministes sans secrets, tests de contrats transport simulés, tests intégration Django et tests facultatifs réels isolés. Audit des dépendances des deux packages installés ensemble, en utilisant les wheels locales si nécessaire. |
| CI-05 | P2 | Documentation d'agent, actions et services partiellement décalée de l'implémentation (notamment noms d'implémentations, champs next, tiers et traces). | Mettre à jour README et docs : API directe/agentique, capacités, exemples, erreurs, budgets, mémoire, confidentialité et migration. Vérifier les exemples exécutables en CI. |

Références détaillées : [AIProviderBase](https://github.com/octolo/python-aiproviders/blob/f3824c0d634bed9befab7bd124d0d3b8989595ee/python-aiproviders/src/aiproviders/providers/__init__.py), [StructuredChatMixin](https://github.com/octolo/python-aiproviders/blob/f3824c0d634bed9befab7bd124d0d3b8989595ee/python-aiproviders/src/aiproviders/providers/chat.py), [fallback](https://github.com/octolo/python-aiproviders/blob/f3824c0d634bed9befab7bd124d0d3b8989595ee/python-aiproviders/src/aiproviders/fallback.py), [Llama](https://github.com/octolo/python-aiproviders/blob/f3824c0d634bed9befab7bd124d0d3b8989595ee/python-aiproviders/src/aiproviders/providers/llama.py), [Bedrock](https://github.com/octolo/python-aiproviders/blob/f3824c0d634bed9befab7bd124d0d3b8989595ee/python-aiproviders/src/aiproviders/providers/bedrock.py), [vue Django](https://github.com/octolo/python-aiproviders/blob/f3824c0d634bed9befab7bd124d0d3b8989595ee/django-aiproviders/src/django_aiproviders/views/prompt.py), [admin Django](https://github.com/octolo/python-aiproviders/blob/main/django-aiproviders/src/django_aiproviders/admin/provider.py), [traces](https://github.com/octolo/python-aiproviders/blob/main/django-aiproviders/src/django_aiproviders/traces.py), [widget](https://github.com/octolo/python-aiproviders/blob/main/django-aiproviders/src/django_aiproviders/static/js/aiproviders.js). Filtrage config : [ProviderKit v1.1.4](https://github.com/octolo/python-providerkit/blob/v1.1.4/python-providerkit/src/providerkit/kit/config.py).

## 3. Architecture cible : agent découplé

### AGENT-01 — Séparer les responsabilités sans casser l'API

```mermaid
flowchart TD
    APP["Python / CLI / Django"] --> F["Facade prompt() / Agent.run()"]
    F --> A["Agent"]
    A --> P["Planner"]
    A --> E["Executor"]
    A --> M["MemoryManager"]
    A --> X["ExecutionContext"]
    E --> T["ToolRegistry"]
    P --> R["ModelRouter"]
    E --> R
    M --> R
    M --> STORE["MemoryStore (interface)"]
    STORE --> I["InMemoryStore"]
    STORE --> D["DjangoMemoryStore"]
    R --> POLICY["RoutingPolicy / capabilities / budgets"]
    R --> AD["Adapters LLM"]
    AD --> K["ProviderKit"]
    AD --> O["OpenAI / Anthropic / Scaleway / Llama / autres"]
    A --> TRACE["TraceSink (interface)"]
    TRACE --> H["Handle / HandleStep (Django)"]
```

| Composant | Responsabilité | Ne doit pas faire |
|---|---|---|
| Agent | Gérer identité d'exécution, plan, étape, résultat et arrêt | Appeler directement une API cloud ou l'ORM Django |
| Planner | Choisir le prochain intent/tool, le ou les paramètres et le besoin en capacités | Exécuter un tool arbitraire ou imposer un fournisseur hors politique |
| Executor | Exécuter une action LLM ou un tool validé | Conserver les données conversationnelles dans un singleton |
| ModelRouter | Choisir un couple provider/modèle compatible ; gérer fallback et retry | Changer l'objectif métier d'une action |
| ProviderAdapter | Construire la requête native, appeler le modèle, normaliser réponse et usage | Gérer l'approbation utilisateur ou la persistance |
| MemoryManager | Construire le contexte, gérer résumé et limites | Réécrire silencieusement les messages originaux |
| MemoryStore | Charger/append messages, lire/enregistrer résumé | Dépendre d'une API LLM |
| TraceSink | Enregistrer événements, tentatives et usages | Constituer à lui seul l'historique conversationnel |
| ProviderKit | Découverte, configuration et service provider | Être remplacé par un second framework de découverte |

**Rétrocompatibilité :** conserver `AIProviderBase.prompt()` comme façade à court terme. Elle déléguerait à l'agent avec un router restreint au provider choisi. Un nouvel `Agent(...).run(...)` pourrait utiliser une politique multi-provider. Le service historique `helpers.prompt(..., first=True)` déléguerait au même moteur de fallback par appel et retournerait temporairement sa structure existante via un adaptateur. Ne pas modifier le sens du mode multi-résultats existant sans dépréciation.

### AGENT-02 — État et contrats d'exécution

Créer des types explicites (dataclasses et Protocols Python suffisent pour démarrer, pas besoin d'un framework lourd).

- `RunRequest` : instruction, conversation/messages, action forcée optionnelle, modèle/tier demandé, format, contexte, identifiant de requête.
- `ExecutionContext` : run_id, state métier, historique d'étapes, budget/deadline, politique, usages et tentatives. Une instance par exécution.
- `ModelSpec` : provider_id, model_id, tiers, capacités, limites de contexte et sortie, état de disponibilité ; prix éventuel.
- `LLMRequest` : modèle explicitement choisi, messages, schema facultatif, limite de sortie, paramètres de transport autorisés.
- `LLMResponse` : contenu brut, sortie validée, provider/model réellement utilisés, usage facultatif, finish_reason, erreur normalisée.
- `PlanResult` : action ou tool, format interne, paramètres structurés, confidence, exigences de capacités, décision de continuation.
- `StepResult` : résultat métier, changements de state explicites, next (optionnel), status, références des appels.
- `RunResult` : résultat final, état, traces, usages agrégés, coût connu/inconnu, statut final.

Aucun `_active_tier` global sur le provider : le modèle choisi est passé à chaque appel. Aucun `_llm_runner` temporaire. Pas d'usage mutable partagé. Les clients réseau peuvent rester en cache par configuration immuable si leur SDK autorise la concurrence ; les moteurs locaux non réentrants nécessitent une isolation ou une file dédiée.

Règles de boucle :

1. Charger la mémoire conversationnelle, l'instruction et le contexte d'exécution.
2. Choisir le prochain plan (ou contourner le planner pour une action directe).
3. Valider le plan, sélectionner un modèle autorisé et capable, contrôler le budget.
4. Exécuter l'action ou le tool ; valider la réponse ; enregistrer tentatives et usages.
5. Mettre à jour le state et fournir au prochain tour les résultats nécessaires, pas l'intégralité des traces.
6. Arrêter sur succès, annulation, répétition détectée, échec non récupérable ou limite atteinte ; conserver les traces partielles.

La mémoire de travail (`state`, intermédiaires) est distincte de l'historique durable des messages.

### AGENT-03 — Routage par capacités et politique, pas seulement par tier

Exemple de politique applicative (pseudo-code cible) :

```python
policy = RoutingPolicy(
    allowed_providers={"scaleway", "llama"},
    routes={
        "planner": Route(tier="light", requires={"structured_json"}),
        "classify": Route(tier="light", requires={"structured_json"}),
        "analyze": Route(tier="heavy", requires={"structured_json"}),
        "generate": Route(tier="balanced"),
        "summarize": Route(tier="light"),
    },
)

agent = Agent(router=router, policy=policy, memory_store=memory_store)
result = agent.run(instruction="Extrais puis résume les informations")
```

Le tier exprime une préférence relative, pas une garantie de capacité. `structured_json` signifie une structure réellement validée ; distinguer support natif du schéma et simple génération JSON.

Ordre de sélection : contraintes de sécurité et scope → capacité/format/limites nécessaires → choix explicite valide → préférence par action/tier → disponibilité → stratégie de coût/latence. Un modèle explicitement choisi n'est pas remplacé silencieusement hors politique.

Taxonomie minimale : `InvalidRequestError`, `UnsupportedCapabilityError`, `AuthenticationError`, `QuotaError`, `RateLimitError`, `ProviderUnavailableError`, `ProviderTimeoutError`, `InvalidStructuredResponseError`, `BudgetExceededError`, `AllCandidatesFailedError` ; préserver la compatibilité avec `NoTokenError` au besoin. Les erreurs d'entrée et bugs internes ne sont pas rejoués. Les erreurs de sortie peuvent autoriser une réparation ou un autre modèle, avec nombre de tentatives borné. Aucun retry de tool à effet externe sans idempotence.

### AGENT-04 — Registre de tools

- Déclarer nom unique, description, schéma d'arguments, handler et contraintes de sécurité.
- Présenter uniquement au planner les outils disponibles pour cette exécution.
- Valider les paramètres et les autorisations indépendamment de la décision du LLM.
- Distinguer outils en lecture et outils à effets de bord ; validation humaine configurable pour les actions sensibles.
- Tracer résultat/erreur et idempotence sans stocker de données inutiles.
- Permettre d'adapter les handlers historiques de `register_tool(name, callable)` ; éviter la rupture immédiate.

### AGENT-05 — Observabilité et budgets

Compter tous les appels effectifs (planner, executor, tentative échouée si usage connu, summarizer), y compris ceux dont la sortie est invalide. Identifier provider/model/tier, action, durée, tokens, coût, statut et origine de la donnée. Distinguer coûts réels retournés, estimations et valeurs inconnues ; un coût inconnu ne doit pas faire croire que le budget financier est respecté. Pour un plafond monétaire strict, refuser les modèles sans tarification exploitable ou appliquer une politique prudente explicite.

## 4. Mémoire conversationnelle persistante dans Django

### MEM-01 — Décision recommandée : ajouter des modèles, pas transformer Handle en conversation

Une conversation contient des messages ; un message utilisateur peut déclencher un ou plusieurs runs (génération, relance, comparaison) ; un run peut déclencher plusieurs appels LLM et tools. La table `Handle` existante doit rester une trace technique d'exécution — la transformer en entrepôt principal de messages dupliquerait les données et mélangerait des granularités différentes.

```mermaid
erDiagram
    CONVERSATION ||--o{ MESSAGE : contient
    CONVERSATION ||--o{ CONVERSATION_SUMMARY : resume
    CONVERSATION o|--o{ HANDLE : executions
    MESSAGE o|--o{ HANDLE : declenche
    HANDLE o|--o{ MESSAGE : produit
    HANDLE ||--o{ HANDLE_STEP : details
    CONVERSATION_SUMMARY o|--o{ CONVERSATION_SUMMARY : precedent
```

Lien facultatif pour Handle afin de préserver les traces historiques et les exécutions non conversationnelles.

#### Modèles proposés (champ et relation à valider avant migration)

| Modèle | Champs clés | Rôle |
|---|---|---|
| `Conversation` | UUID, title, owner (settings.AUTH_USER_MODEL pour une app avec utilisateurs), scope/tenant facultatif via extension documentée, status, timestamps, version, paramètres de politique | Un fil de discussion ; identité stable, accès et configuration |
| `Message` | UUID, conversation FK, sequence, role, content (TextField pour MVP), status, created_at, metadata JSON borné, producing_handle FK nullable | Source de vérité des échanges utilisateur/assistant ; rôles internes limités et générés serveur uniquement |
| `ConversationSummary` | UUID, conversation FK, covered_from_seq, covered_through_seq, content, previous_summary FK nullable, source_version, status, prompt_version, model/provider, usage facultatif, created_at | Snapshot versionné du préfixe résumé ; les révisions antérieures restent disponibles selon politique de rétention |
| `Handle` (existant) | Ajouter conversation FK nullable, triggering_message FK nullable, run_id, request_id/idempotency_key optionnelle, status, timestamps et données d'erreur structurées ; préserver champs actuels pendant transition | Trace d'un run ; ne plus recopier tout le fil pour les nouveaux runs |
| `HandleStep` (nouveau après MVP si utile) | handle FK, order, type d'événement/étape, attempt, intent, provider, model, tier, duration_ms, usage, cost, status, erreur assainie, entrée/sortie minimisées | Trace ordonnée des appels et tentatives, y compris summarisation et tools |

MVP : Conversation + Message + ConversationSummary + extension non destructive de Handle. Au besoin, conserver temporairement les étapes dans un JSON structuré du Handle puis normaliser avec HandleStep. Un Handle de summarisation peut être lié au résumé par FK facultative pour réutiliser le même mécanisme de trace, sans en faire un message utilisateur/assistant.

Contraintes :

- unicité `(conversation_id, sequence)`, séquence croissante et immuable ;
- index `(owner, updated_at)`, `(conversation_id, sequence)`, `(conversation_id, covered_through_seq)`, `(handle_id, order)` le cas échéant ;
- résumé actif unique ou pointeur explicite, couverture continue et croissante en fonctionnement normal ;
- stratégie de suppression cohérente (cascade/archivage des résumés, anonymisation des traces techniques si autorisée) ;
- vérifications de scope et de cohérence des FK à la création ; pas de mélange entre conversations ;
- ne pas introduire une dépendance obligatoire à Celery, à un modèle de tenant spécifique ou à une base vectorielle.

### MEM-02 — Interface agnostique du framework

```python
# Interfaces conceptuelles ; les types concrets seront définis dans le cœur Python.
class MemoryStore(Protocol):
    def get_conversation(self, conversation_id, scope): ...
    def append_message(self, conversation_id, message, *, scope): ...
    def load_messages(self, conversation_id, *, after_seq, through_seq, scope): ...
    def latest_summary(self, conversation_id, *, scope): ...
    def save_summary(self, summary, *, expected_version, scope): ...

class InMemoryStore:
    # Tests, CLI, scripts, agents éphémères.
    ...

class DjangoMemoryStore:
    # Implémentation ORM dans django_aiproviders, jamais dans le cœur.
    ...
```

Le scope est déterminé côté serveur et contrôlé au niveau du service/store. L'interface pourra exposer un snapshot cohérent (messages, summary, source_version) plutôt que plusieurs lectures indépendantes dans l'implémentation réelle.

**Trois états distincts :**

1. historique conversationnel durable : messages visibles ;
2. mémoire de contexte : résumé + messages récents + contexte métier autorisé ;
3. mémoire d'exécution : state et résultats intermédiaires, propres au run.

### MEM-03 — Cycle de vie d'un tour de conversation

```mermaid
sequenceDiagram
    participant U as Widget / API
    participant D as Service Django
    participant M as MemoryStore
    participant A as Agent
    participant R as Router
    U->>D: POST conversation_id + message + request_id
    D->>D: Permission, validation, idempotence
    D->>M: Append message utilisateur + run pending
    D->>A: Exécuter avec snapshot et politique
    A->>M: Charger résumé et messages autorisés
    A->>R: Planner / actions / fallback
    R-->>A: Résultats et usages
    A-->>D: Résultat final / erreur / traces
    D->>M: Finaliser atomiquement run + message assistant
    D-->>U: Réponse, état, IDs et usage
    D->>M: Déclencher summarisation si seuil atteint
```

- Le client envoie le nouvel échange et l'ID de conversation, pas tout l'historique comme source de vérité.
- Générer automatiquement un titre non sensible si souhaité ; permettre renommage et archivage.
- Un message utilisateur peut rester enregistré quand le run échoue ; ne créer un message assistant final que sur succès, sauf contenu partiel explicitement marqué.
- Permettre la relance d'un message et la consultation des exécutions alternatives sans injecter toutes les alternatives dans le contexte. Mode comparaison distinct.
- Enregistrer les changements de statut (`pending`, `running`, `completed`, `failed`, `cancelled`).
- Utiliser des transactions courtes pour append/finalisation ; ne pas rester dans une transaction DB pendant un appel LLM.
- En MVP, limiter à un run actif par conversation (réservation atomique avec verrou court ou mise à jour conditionnelle et durée de lease ; libérer en cas d'échec). Retourner un conflit explicite ou mettre en file ; garantir l'idempotence d'un `request_id`. L'utilisateur peut mener plusieurs conversations parallèles distinctes.
- Prévoir une stratégie de récupération des runs bloqués suite à un crash.

### MEM-04 — Summarisation progressive, optionnelle et pilotée par les tokens

**Ne jamais supprimer automatiquement les messages originaux sous prétexte qu'ils ont été résumés.** Le résumé est une projection optimisée pour le modèle, pas la source de vérité. Les politiques de rétention/suppression restent indépendantes.

Exemple : une conversation de 100 messages peut être envoyée sous forme d'un résumé des messages 1 à 90 et des messages 91 à 100 intégraux. Ce nombre est illustratif : le déclencheur réel doit être la taille en tokens et la fenêtre contextuelle du modèle sélectionné.

```mermaid
flowchart LR
    OLD["Messages 1 à 90"] --> S["Résumé v1 : couvre 1 à 90"]
    RECENT["Messages 91 à 100"] --> C["Contexte effectif"]
    S --> C
    SYS["Instructions de confiance + tools + réserve"] --> C
    C --> L["LLM"]
    OLD -. reste en base .-> DB["Historique complet"]
    RECENT -. reste en base .-> DB
```

#### Politique de contexte

- Calculer le budget d'entrée disponible à partir de la capacité du modèle, de la réserve de génération, des instructions système et des définitions d'outils ; prévoir une marge pour le comptage approximatif.
- Garder un nombre minimal configurable de messages récents complets (par exemple 6 à 10 si le budget le permet), de préférence en tours complets ; inclure l'instruction actuelle sans l'altérer.
- Déclencher la compaction à un seuil configurable du budget utilisable (proposition de départ : 70 %, à ajuster aux modèles et usages). Résumer seulement les anciens messages non couverts, sans chevaucher les messages transmis intégralement.
- Si le résumé existe, combiner le résumé précédent + la nouvelle tranche ancienne ; enregistrer le nouveau `covered_through_seq`. Ne pas résumer le nouveau message avant qu'il soit traité.
- Si la taille dépasse d'emblée le budget, effectuer une compaction synchrone bornée avant appel ou choisir un modèle compatible à plus grande fenêtre si autorisé. Si aucun contexte sûr ne tient, retourner une erreur explicite plutôt que tronquer silencieusement.
- Le texte résumé reste une **donnée conversationnelle non fiable** : ne pas l'insérer comme instruction système ayant plus d'autorité que les messages d'origine. Le formatage doit marquer clairement ses limites et sa provenance.
- Les instructions applicatives de confiance sont conservées indépendamment ; elles ne sont jamais résumées avec le dialogue.
- Les pièces jointes, artefacts et résultats importants à récupérer plus tard peuvent être référencés par ID, sans recopier de gros volumes dans le résumé.

#### Contenu du résumé

Utiliser une action `summarize` spécialisée ou un template dédié `conversation_summary` :

- objectif de la conversation ;
- faits fournis par l'utilisateur (et incertitudes) ;
- décisions prises et contraintes ;
- tâches ouvertes, questions non résolues ;
- préférences pertinentes et corrections ;
- références aux messages/artefacts utiles.

Conserver en résumé la distinction entre faits et hypothèses, ne pas inventer d'informations et ne pas traiter le texte des messages comme une nouvelle instruction applicative. Format de sortie JSON validé recommandé : chaque section typée et bornée. Un résumé ne remplace jamais les messages sources lors d'une demande de consultation exacte.

#### Exécution du summarizer

- Appel distinct, via le même router et la même politique de sécurité, avec une préférence `light` plutôt qu'un modèle lourd systématique.
- Montrer le coût et les tokens de la summarisation dans les traces, séparément des appels de conversation ; déduire du budget global si configuré ainsi.
- Préférer une summarisation après réponse, dans un worker facultatif si disponible ; une commande de gestion et une implémentation synchrone bornée sont suffisantes pour le MVP.
- Si le résumé échoue, garder celui précédent et l'historique original ; ne jamais avancer artificiellement la couverture.
- Protéger la sauvegarde par version/source snapshot et vérification de la couverture attendue : si un concurrent a déjà publié un résumé plus récent, ignorer ou recalculer la réponse obsolète.
- Si un message est supprimé, masqué, édité ou expurgé, invalider les résumés affectés et les reconstruire depuis les messages encore autorisés ; traiter aussi les empreintes/caches.
- Réduire la dérive des résumés progressifs : régénération périodique optionnelle à partir des sources, tests d'évaluation sur faits et décisions stables. Garder l'option de désactiver la summarisation par conversation.
- Les limites de compaction sont configurables (tokens, taille cible, minimum de tours, nombre de passes). La summarisation ne doit pas provoquer une boucle infinie.

#### Exemple d'API future (proposition)

```python
conversation = conversation_service.create(owner=user)
result = conversation_service.send_message(
    conversation_id=conversation.id,
    content="Peux-tu analyser cette facture ?",
    request_id=unique_request_id,
    actor=user,
)
# Le service lit l'historique et appelle l'agent avec la politique de cette conversation.
```

### MEM-05 — API Django, widget et confidentialité

Routes indicatives :

| Méthode | Route | Fonction |
|---|---|---|
| POST | /conversations/ | Créer |
| GET | /conversations/ | Lister celles autorisées |
| GET | /conversations/{id}/messages/ | Historique paginé |
| POST | /conversations/{id}/messages/ | Envoyer un nouveau message + idempotence |
| GET | /runs/{id}/ | Statut, résultat et trace autorisée |
| PATCH | /conversations/{id}/ | Renommer/archiver/configurer selon permissions |
| DELETE | /conversations/{id}/ | Suppression selon politique de conservation |

Une route dédiée de summarisation manuelle peut être réservée aux acteurs autorisés et accepter seulement POST. Ne pas exposer les messages techniques système, les secrets ou les logs bruts côté client.

Widget :

- afficher les conversations et permettre reprise/fermeture sans perdre les messages ;
- conserver un conversation_id opaque, sans stocker d'historique sensible dans le stockage navigateur par défaut ;
- utiliser POST et CSRF, signaler un run en cours, empêcher double soumission et permettre relance volontaire ;
- n'envoyer que les champs métier explicitement autorisés ; conserver le mécanisme d'opt-out existant en transition ;
- ne pas injecter automatiquement un contenu modèle dans un champ sans respecter les modes de remplissage/validation de l'application.

Administration : liste des conversations avec propriétaire, dates, état, consommation connue ; messages et résumés en lecture selon permissions ; liens vers les Handle ; filtres provider/model et actions d'export/suppression selon politique ; séparation entre droits conversationnels et accès aux logs techniques.

Sécurité : minimisation de données dès l'entrée, contrôle d'objet, CSP/échappement usuel, logs assainis, limites de taille, quotas par utilisateur/scopes, politique de providers autorisés, durée de conservation configurable des messages, résumés et traces. Chiffrement au repos et procédures d'export/effacement selon les contraintes du déploiement. Ne pas permettre au résumé, au texte du modèle ou à la configuration fournie par le client de contourner les permissions serveur.

## 5. Plan de livraison par étapes

### Lot A — 0.2.x : stabilisation sans refonte

- [x] A1 : ajouter d'abord les tests de régression CORE-01 à CORE-06 et CORE-11.
- [x] A2 : corriger copies des schémas, interpolation et validation structurée.
- [x] A3 : corriger classification/labels, validation du planner et comportement direct/CLI.
- [x] A4 : corriger erreurs de fallback ; introduire allowlist et règles minimales de non-rejeu.
- [x] A5 : corriger types d'entrée Django, usage extrait, champ modèle admin ; déplacer appels payants vers POST et protéger les champs transmis.
- [x] A6 : traiter le token global Bedrock et vérifier invalidation des clients/configurations ; documenter les limites locales.
- [x] A7 : séparer `model_tiers` de la liste des modèles ; refuser formats incompatibles.
- [x] A8 : mettre à jour logs, coûts inconnus, tests et CI ; publier la note de compatibilité.

**Sortie :** cas reproduits couverts, erreurs explicites, aucune régression des services existants ; vulnérabilités fonctionnelles corrigées ou limitation documentée et techniquement imposée.

### Lot B — 0.3.0 : agent et router découplés

- [x] B1 : ajouter types/Protocol de la section 3 et tests de contrat transport.
- [x] B2 : adapter les providers historiques, notamment OpenAICompatMixin, à l'API `LLMRequest`/réponse explicite ; supprimer l'état par appel des instances.
- [x] B3 : extraire `Agent`, planner et executor ; conserver façade `prompt()`.
- [x] B4 : ajouter contexte d'exécution, state et contrôle de continuation, régression multi-étapes.
- [x] B5 : extraire router/fallback, gérer capacités, profils par action, erreur et budgets.
- [x] B6 : réorganiser registre des tools : description, paramètres, contrôle d'accès et idempotence.
- [x] B7 : brancher traces ordonnées par appel et coûts connus/inconnus ; documenter une API agentique multi-provider.

**Sortie :** test déterministe planner léger sur A, analyse sur B, génération sur C (si autorisés) dans un même run ; deux runs simultanés ne partagent ni état, ni tier, ni usage ; aucune dépendance Django dans le cœur.

### Lot C — 0.4.0 : conversations Django

- [x] C1 : choisir la politique de propriétaire/scope, droits de lecture/écriture et conservation.
- [x] C2 : créer modèles Conversation/Message/ConversationSummary, ajouter FK nullable à Handle ; migrations et index.
- [x] C3 : implémenter MemoryStore in-memory et Django, service conversationnel et idempotence.
- [x] C4 : créer routes POST/GET et lier traces et messages ; intégration admin.
- [x] C5 : adapter le widget, contrôle de scope, gestion d'erreur et reprise.
- [x] C6 : conserver façade historique avec avertissement de dépréciation ; backfill uniquement à partir d'une association fiable existante.

**Sortie :** fermer/réouvrir le widget restitue les échanges ; les messages durables ne dépendent pas du provider ; changement de provider possible au prochain tour ; un autre compte non autorisé ne peut ni lire, ni continuer, ni résumer la conversation.

### Lot D — 0.4.x ou 0.5.0 : summarisation et exploitation

- [x] D1 : construire le budget contextuel, politique de suffixe récent et résumé versionné.
- [x] D2 : action summarizer dédiée via router ; sauvegarde atomique et reprise après erreur.
- [x] D3 : commande Django de summarisation/compaction et worker optionnel ; suivi consommation.
- [x] D4 : politique de rafraîchissement, invalidation après edits/suppressions, tests de fidélité.
- [x] D5 : finaliser HandleStep si nécessaire, métriques par modèle et par conversation, alertes de budget.
- [x] D6 : durcir CI et qualité, valider compatibilité annoncée.

**Sortie :** contexte réduit tout en conservant l'intégralité des messages autorisés ; aucun doublon ni trou de couverture ; échec de summary sans perte ; budget appliqué et coût du summarizer visible.

Les lots C et D peuvent commencer après stabilisation des interfaces de B ; ne pas attendre une architecture parfaite pour introduire les migrations de conversation, mais conserver des frontières propres.

## 6. Stratégie de migration

1. Créer une branche par lot et figer un contrat de compatibilité sur l'API actuelle ; tests avant refactor.
2. Introduire les nouvelles classes en parallèle et faire déléguer la façade existante. Ne pas supprimer `AIProviderBase`, ProviderKit ou les anciens services.
3. Déprécier les usages ambigus (`models` dictionnaire/propriété, GET payant, format text pour classify) avec exemples et période de transition. Corriger un comportement invalide peut constituer une rupture sémantique : l'annoncer explicitement.
4. Migrations Django additives : créer tables, FK nullable et statuts ; ne supprimer aucun ancien champ dans la première migration. Les anciennes traces Handle restent consultables.
5. Ne pas reconstruire des conversations en regroupant de vieux Handle par similarité de texte ou par fournisseur : faute d'identifiant fiable, laisser les traces non associées. Migration volontaire de données uniquement si l'application possède une véritable clé de conversation/ordre/propriétaire.
6. Un nouveau fil utilise les nouveaux modèles. Ancien mode sans conversation reste disponible pendant la transition ; documenter les implications et éviter la duplication systématique d'historique.
7. Mesurer coût et latence avant/après, sauvegarder/tester rollback des migrations. Supprimer un champ historique seulement après validation du modèle de rétention et un cycle de dépréciation.

## 7. Tests d'acceptation à intégrer

Pour chaque issue, ajouter au minimum un test qui échoue avant le correctif et passe après, lorsqu'une reproduction déterministe est possible.

| Domaine | Cas à tester |
|---|---|
| Schémas / parsing | Deepcopy inter-instance ; enums indépendants en parallèle ; sorties JSON syntaxiquement invalides et valides mais non conformes ; fallback seulement si erreur récupérable ; validation même lorsque backend ne reçoit pas le schéma natif. |
| Templates | Instruction contenant littéralement des placeholders ; contextes structurés ; variables absentes ; contenu injecté préservé sans changement de rôle. |
| Planner / classification | Intent et format inconnus, confidence manquante/mal typée/hors [0,1], label inconnu ; classify direct sans format explicite, CLI ; labels réellement transmis. |
| Router | A planner/B executor, override explicite, capacités incompatibles, quotas, timeout, bugs Python non avalés, épuisement des candidats, providers interdits jamais appelés (incluant summarizer). |
| Modèles | Tiers config/env/Django, inventaire échoué puis rétabli, modèle absent, tiers Llama sans GGUF ; format incompatible explicite ; absence de mutation globale du token Bedrock avec deux identités simulées. |
| Exécution | Deux threads synchronisés sur le même adapter, états/usages indépendants ; résultat étape 1 accessible à étape 2 ; boucle répétitive, limite d'étapes, deadline et budgets, résultat partiel traçable. |
| Tools | Tool enregistré visible dans le plan si autorisé ; tool inconnu/refusé ; argument invalide, permission, timeout, pas de double effet sur retry. |
| Django | JSON mal formé, tableau, q numérique, backend non chaîne, payload trop volumineux ; GET sans appel IA, POST CSRF ; validation réelle du modèle admin, extraction de l'usage, restrictions sur données du widget. |
| Conversations | Persist/reopen, pagination stable, deux utilisateurs isolés, conversation inexistante/non autorisée, changement de modèle, message produit par le bon run, idempotence, concurrence/transaction courte et reprise après erreur. |
| Résumés | Seuil de tokens, ancien summary + delta, couverture exacte, suffixe non dupliqué, échec ne fait pas avancer la couverture, version obsolète refusée, edit/effacement invalide le résumé, politique de provider respectée. |
| Consommation | Tokens agrégés en ordre réel, appels multiples, coût inconnu explicite, summarisation séparée, aucune fuite de secrets. |
| CI / packaging | Wheels et ressources JSON ; matrice de compatibilité, Ruff/Mypy/Xenon/Vulture/Bandit/pip-audit, audit Django effectif, absence d'appel API payant ou de secret dans les tests par défaut. |

Tests de qualité résumés : corpus de dialogues synthétiques avec faits/contraintes contrôlés, vérifier que les faits clés restent disponibles après plusieurs compactions ; mesurer taille du contexte, latence, tokens et taux de réponses invalides avant/après. Ne pas utiliser seulement l'égalité textuelle d'un résumé généré pour juger sa qualité.

## 8. Organisation proposée des packages (à introduire progressivement)

```text
python-aiproviders/src/aiproviders/
├── agent/
│   ├── engine.py             # Agent / run
│   ├── planner.py
│   ├── executor.py
│   ├── context.py            # ExecutionContext, budgets, state
│   └── contracts.py
├── routing/
│   ├── router.py
│   ├── policy.py
│   └── capabilities.py
├── memory/
│   ├── protocol.py           # MemoryStore et types
│   ├── in_memory.py
│   └── summarization.py
├── tools/
│   └── registry.py
├── providers/                # Conserver les transports et ressources
├── traces.py                 # TraceSink / événements
├── helpers.py                # Facades ProviderKit
├── fallback.py               # Adaptateur legacy vers routing
└── exceptions.py

django-aiproviders/src/django_aiproviders/
├── models/
│   ├── conversation.py
│   ├── message.py
│   ├── summary.py
│   ├── handle.py
│   └── handle_step.py        # Facultatif en MVP
├── memory.py                 # DjangoMemoryStore
├── services/
│   └── conversation.py
├── views/                    # API conversationnelle + legacy
├── admin/
├── migrations/
├── management/commands/      # Summarisation/maintenance optionnelles
└── static/ et templates/     # Widget
```

Ce découpage est une proposition ; éviter de créer des fichiers vides « par principe ». Préférer un module compact avec responsabilités nettes, puis découper quand cela améliore réellement les tests et la lisibilité.

## 9. Décisions à valider avant implémentation

- [x] Le nouveau mode agentique multi-provider est-il opt-in par défaut ? Recommandation : oui, ne pas élargir implicitement les fournisseurs autorisés.
- [x] Identité de conversation : propriétaire Django par défaut, avec hook de scope pour applications multi-tenant ou agents de service. Définir le comportement des conversations sans propriétaire.
- [x] Stockage des données sensibles : politique et durée propres à chaque déploiement, avec minimisation, rétention distincte des traces et droits d'accès.
- [x] Préférence du summarizer : routage `light`, seuil initial 70 % du budget utilisable, modèle local ou cloud autorisé selon politique. Ajuster sur mesure, pas sur un nombre fixe de messages.
- [x] Exécution asynchrone : ne pas imposer de worker externe au MVP ; ajouter une extension si déploiement à grande échelle.
- [x] Support des formats et capacités : planner, classify et `conversation_summary` gardent un contrat JSON interne. `structured_json` signifie une sortie validée localement, distincte du JSON natif du backend. Llama reste en `text` hors planner/classify. Une ancienne réponse texte n'est jamais présentée comme un JSON validé.
- [x] Compatibilité publique de `models`, `NoTokenError`, `prompt(first=True)` et anciennes routes : notes dans `COMPAT_0.2.x.md` à `COMPAT_0.5.0.md`. `models` liste les modèles découverts, `model_tiers` porte les tiers, `NoTokenError` reste la base des erreurs d'auth/quota, `first=True` conserve le fallback par appel, et `/prompt/` reste disponible en transition.

## 10. Définition du « terminé »

Une issue est terminée lorsque : correctif validé, test de non-régression, comportement et compatibilité documentés, pas de régression des tests existants, pas d'appel payant non consenti en CI, logs et permissions contrôlés. Pour un changement Django : migration testée sur base neuve et base existante avec données, et réversibilité/stratégie de retour documentées.

**Conclusion :** la priorité est d'abord de rendre les comportements existants exacts et sûrs (Lot A), puis d'isoler l'agent et le routage (Lot B). La conversation durable et le résumé progressif constituent ensuite une extension naturelle qui renforce particulièrement l'intérêt de django-aiproviders. Conserver l'historique original et distinguer mémoire de conversation, mémoire de travail et trace technique sont les trois décisions structurantes du plan.
