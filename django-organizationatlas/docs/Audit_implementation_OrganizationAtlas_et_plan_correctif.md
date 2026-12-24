# OrganizationAtlas — Audit de l'implémentation et plan correctif

**Document à remettre à Cursor, Grok ou à un agent de développement.**

- Dépôt : [octolo/python-organizationatlas](https://github.com/octolo/python-organizationatlas)
- Branche auditée : `main`
- Référence exacte : [fa51bb03611b80a7660b28bb9e5ec43479e63ac7](https://github.com/octolo/python-organizationatlas/commit/fa51bb03611b80a7660b28bb9e5ec43479e63ac7), commit du 24 décembre 2026.
- Cahier d'architecture de référence : `django-organizationatlas/docs/Plan_integration_extraction_documentaire_Django.md`.
- Nature de la revue : lecture statique ciblée des composants d'extraction, comparaison au cahier d'architecture et consultation des résultats et journaux GitHub Actions. Aucun changement de code ni exécution autonome de l'application ou des tests dans l'environnement de production.
- Statut : constats au commit indiqué ; les corrections proposées ne sont pas encore implémentées ni vérifiées.

## 0. Mission de l'agent de développement

Comparer ce rapport avec l'état **réel** de la branche utilisée pour le développement. Les numéros de lignes renvoient au commit de l'audit et peuvent avoir changé. Relire le code actuel avant de modifier un composant. Si une anomalie a déjà été corrigée, fournir la référence du correctif et le test qui le démontre.

Le but n'est pas de refaire l'application. Préserver la séparation des packages, les modèles métier existants lorsqu'ils sont adaptés, les intégrations avec aiproviders, les fonctionnalités de validation, les tests et les données déjà validées. Prioriser la fiabilité des faits, des identités et des opérations métier plutôt que l'accumulation de bibliothèques et de règles spécifiques.

Pour chaque point ci-dessous :

1. Vérifier le constat et reproduire le comportement sur une fixture minimale.
2. Ajouter un test qui échoue avant la correction lorsque cela est possible.
3. Proposer le plus petit correctif cohérent avec le reste de l'architecture.
4. Mettre à jour le contrat de données et les tests d'intégration si nécessaire.
5. Mesurer les régressions sur le corpus existant et le corpus indépendant.
6. Fournir un résultat vérifiable, avec fichiers modifiés, tests exécutés et limites restantes.

Ne pas prétendre avoir testé les parcours non exécutés. Ne pas appliquer de migration destructrice, fusionner des identités, effacer l'historique, envoyer des documents confidentiels à un fournisseur externe ni modifier des données de production sans autorisation. Les opérations métier doivent rester soumises à une validation humaine. Les exemples juridiques de ce rapport sont des cas d'extraction illustratifs, pas des règles de qualification juridique exhaustives.

---

## 1. Synthèse de l'audit

L'implémentation est déjà bien engagée : le pipeline documentaire, les modes NLP/LLM/hybride, la représentation canonique, les métriques et le workflow de propositions sont présents. Le risque majeur réside dans le **contrat sémantique entre l'extraction et l'intégration métier**.

Le moteur reconnaît des mots et relations candidates mais ne conserve pas toujours leur statut factuel, leur identité, leurs preuves et leurs associations. Il peut aussi faire une intégration à partir d'une simple proximité textuelle. Une IA qui enrichit une extraction erronée sans pouvoir la contredire ne résout pas ce problème.

| Exigence initiale | État au commit audité | Écart principal |
|---|---|---|
| Lecture multiformat | Implémentée | Compléter mesure qualité et erreurs par page |
| OCR conditionnel | Implémenté en partie | OCR de tout le PDF déclenché par une page faible ; qualité native sommaire |
| Représentation documentaire canonique | Partielle | Blocs plats, tableaux et provenance simplifiés |
| Réutilisation du texte | Implémentée | Clé de cache incomplète ; versions historiques à protéger |
| Métadonnées techniques | Partielle | Résultat et représentation dans search_data ; pas de stratégie complète d'artefacts/versionning constatée |
| NLP / LLM / hybride | Implémentés | Sémantique du mode demandé/réel et repli à préciser |
| Fournisseurs d'IA interchangeables | Implémentés via aiproviders | Contrats stricts, politique de sélection et confidentialité |
| Factualité | Insuffisante | Défaut actual, confusion decided/actual, fusion additive |
| Extraction ouverte | Insuffisante | Prédicats reconnus limités, faits inconnus perdus |
| Associations sémantiques | Partielle | Cooccurrence et relations binaires, absence de référents riches |
| Identités | Partielle | Rapprochement par nom/rôle et catégorie owner/officer |
| Destinations Django | Implémentées | Registre à élargir, validation de capacité et de champs |
| Propositions, validation humaine | Implémentées | États et traces à fiabiliser, corrections historisées |
| Dépendances | Partielles | Toutes les AG/événements d'une source peuvent devenir prérequis |
| Transactions | Partielles | Atomiques individuellement, pas par groupe |
| Citations | Partielles | Pas de spans précis et versionnés généralisés |
| Couverture | Partielle | Comparaisons textuelles, distinction traitement/rappel |
| Feedback de revue | Présent | Qualité des exemples, confidentialité et provenance |
| Évaluation | Présente | CI rouge ; options NLP/OCR non testées dans les jobs examinés |

Les priorités P0 désignent des risques de faits faux, d'identités erronées, de corruption de l'intégration ou de perte de traçabilité ; P1 la consolidation de l'architecture ; P2 l'amélioration de la lecture, de l'expérience et des métriques. Elles devront être affinées à partir de la reproduction des anomalies.

---

## 2. Architecture existante : ce qu'il faut conserver

Le monorepo sépare déjà deux packages.

```text
python-organizationatlas/
  src/organizationatlas/extraction/
    text.py               # lecteurs natifs, OCR, normalisation
    canonical.py          # représentation, pages, blocs, Markdown
    engine.py             # extraction et orchestration
    rules.py              # candidats déterministes
    ner.py                # NLP optionnel
    ai.py                 # enrichissement via aiproviders
    evaluate.py           # scores et évaluation

django-organizationatlas/
  src/django_organizationatlas/
    models/extraction.py  # OrganizationAtlasExtractionProposal
    services/extraction.py
    services/proposals.py
    services/capabilities.py
    services/ai_trace.py
    admin/extraction.py
```

Briques positives et à réutiliser :

- Module Python autonome, sans dépendance de l'extraction au modèle Django.
- Parsers multiformats, OCR optionnel, détection de quelques formats et normalisation.
- Empreinte SHA-256 du fichier et réutilisation de la représentation canonique.
- Modes `nlp_only`, `llm_only`, `hybrid` ; configuration IA désactivée par défaut.
- Intégration de `aiproviders` et traçage via `django_aiproviders` lorsqu'il est disponible ; pas de raison démontrée de les remplacer par LiteLLM.
- Réponses JSON, tentatives bornées, repli NLP et instructions traitant le document comme une donnée non fiable.
- Registre de destinations et d'actions, rapprochement existant, empreintes de propositions, choix humain d'identité, groupes et tri topologique.
- Transactions Django et verrouillage individuel de proposition, états de revue, signalement de certains conflits d'actionnariat.
- Métriques, exemples de revue, corpus annoté, holdout indépendant et mode shadow (ne produit pas de nouvelles propositions).

### Architecture cible réconciliée avec l'existant

```mermaid
flowchart TD
    A[Original PDF, scan, bureautique] --> B[Document Engine existant]
    B --> C[Représentation canonique immuable]
    B --> T[Artefacts diagnostics optionnels]
    C --> D[NLP : candidats, non vérités]
    C --> E[LLM interchangeable : lecture sémantique]
    D --> E
    C --> V[Contrôle de preuve et factualité]
    D --> V
    E --> V
    V --> K[Assertions réconciliées et typées]
    K --> R[Résolution des identités et associations]
    DB[Base Django et registre des capacités] --> R
    R --> P[Planificateur ExtractionProposal]
    P --> H[Revue humaine]
    H --> X[Exécution métier contrôlée]
    X --> DB
    H --> F[Feedback et corpus de validation]
```

La couche d'assertions doit devenir le contrat stable. Les extracteurs NLP et LLM sont interchangeables ; ni l'un ni l'autre ne doit obtenir d'accès direct en écriture à l'ORM.

---

## 3. P0 — Résoudre les régressions CI et renforcer le banc d'évaluation

### 3.1 Résultats effectivement observés

Dernière exécution consultée au commit audité : [GitHub Actions — Tests](https://github.com/octolo/python-organizationatlas/actions/runs/51571319075), 24 décembre 2026.

| Job | Résultat |
|---|---|
| [Python 3.11](https://github.com/octolo/python-organizationatlas/actions/runs/51571319075/job/159390473924) | 179 réussis, 2 échoués, 7 ignorés |
| [Python 3.12](https://github.com/octolo/python-organizationatlas/actions/runs/51571319075/job/159390473898) | 179 réussis, 2 échoués, 7 ignorés |
| [Django 5.2 / Python 3.12](https://github.com/octolo/python-organizationatlas/actions/runs/51571319075/job/159390473722) | 343 réussis, 2 ignorés, 21 avertissements |
| Django 5.2 / Python 3.11 | Succès du job |
| Lint, sécurité, audit progressif, maintenabilité et import non-éditable | Succès des jobs |
| Build et installation des wheels | Ignorés après l'échec des tests |

Les deux échecs sont présents dans les deux jobs Python :

**T-01 — `tests/test_extraction_ai.py::test_later_chunk_failure_keeps_deterministic_extraction` (ligne 486)**

Le test simule un fournisseur qui échoue sur un chunk ultérieur. Il attend que Jean Dupont soit toujours retrouvé ; le journal montre `AssertionError: assert 'Jean Dupont' in []`. Les assertions de conservation de `facts` et de statut d'erreur précèdent l'assertion qui échoue. Il ne faut donc pas conclure automatiquement à une perte causée par la fusion IA : l'extraction déterministe initiale peut déjà être vide. Reproduire et comparer résultat initial/résultat de repli, identifier l'effet des dépendances optionnelles.

**T-02 — `tests/test_extraction_corpus.py::test_annotated_corpus_keeps_the_measured_baseline` (ligne 54)**

Rappel moyen des noms sur douze cas : 9,6334 / 12 = 80,28 %, en dessous du seuil de 90 %. Les seuils de F1 global moyen (0,85) et de rappel des événements (0,80) de ce même test ont été franchis avant cet échec ; les valeurs exactes de ces deux métriques ne sont pas affichées dans le journal examiné.

Le [README du corpus](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/python-organizationatlas/tests/corpus/README.md) documente d'autres résultats obtenus avec le NLP local disponible : F1 moyen 0,88 sur 12 cas, rappel des noms 0,94, rappel événements 0,83 ; F1 moyen 0,81 sur 8 cas holdout. Ce sont des valeurs documentées par le dépôt, pas des mesures indépendamment reproduites dans cet audit.

### 3.2 Limite de la CI

Les journaux montrent des tests ignorés faute de spaCy, dateparser, Tesseract et OCRmyPDF, ainsi qu'un test DOC historique nécessitant textutil. Le package expose déjà des extras `nlp`, `ocr`, `extraction`, `ai`, `test` dans son pyproject.toml.

Correctifs :

- Créer une matrice minimale (sans extras) et complète (NLP, modèle français effectivement installé, OCR et langues nécessaires).
- Identifier quels tests doivent réussir sans dépendances optionnelles et lesquels nécessitent explicitement un extra. Ne pas simplement abaisser les seuils pour rendre la CI verte.
- Ajouter des fixtures PDF natif, scanné, mixte et mis en page, avec provenance et attentes.
- Tester les API IA via mocks déterministes ; séparer les évaluations avec un vrai fournisseur, exécutables explicitement sans secrets en CI publique.
- Mesurer la factualité, les associations entité-rôle-événement-date, l'identité, les preuves et les propositions métier. `evaluate.py` score aujourd'hui essentiellement des ensembles names/events/modalities/officers ; cela ne suffit pas pour garantir des relations et dates correctes.
- Distinguer erreurs d'OCR, d'extraction sémantique, de rapprochement et de planification.

**Acceptation :** CI verte dans les environnements annoncés ; tests réellement exécutés avec les composants installés ; seuils non abaissés sans justification ; résumé des résultats, tests ignorés et raisons. Les tests spécifiques aux faits critiques constituent des barrières de régression indépendantes du F1 moyen.

---

## 4. P0 — Factualité : ne plus confondre mention, décision et réalisation

### F-01 — Statut effectif par défaut

Source : [engine.py, lignes 321–336](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/python-organizationatlas/src/organizationatlas/extraction/engine.py#L321-L336), `event_modality()`.

Le code reconnaît certains mots et motifs par regex (rejet, condition, convocation, autorisation) puis retourne `"actual"` si aucun motif ne correspond. Ce défaut transforme l'absence de signal négatif en preuve positive, ce qui n'est pas valide.

Exemple : « La question d'une augmentation de capital est étudiée pour le prochain exercice. » Une mention de l'opération ne suffit pas à affirmer sa réalisation.

**Correction :** retourner une modalité indéterminée pour les mentions non étayées, définir un état positif uniquement lorsqu'une preuve et son contexte soutiennent explicitement ou implicitement le fait. Les règles lexicales sont des indices ou des mécanismes d'abstention, non une source universelle de vérité. Adapter les cas existants où une formulation affirmative réellement attestée doit rester extractible, sans une multiplication d'expressions régulières.

### F-02 — Confusion entre décidé et réalisé dans les propositions

Source : [services/proposals.py, lignes 284–328](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/django-organizationatlas/src/django_organizationatlas/services/proposals.py#L284-L328).

`_event_is_actual()` considère `None` / vide comme actual et accepte à la fois actual et decided. Une décision adoptée est un fait en soi, mais son objet n'est pas automatiquement exécuté.

**Correction :** distinguer deux objets liés, par exemple une décision effectivement adoptée et une opération sous-jacente simplement décidée/autorisée. Les propositions d'opération exigent une preuve de réalisation ; les propositions de décision exigent une preuve d'adoption. Préserver les décisions et autorisations comme connaissances, même sans modèle dédié, dans une destination générique. Ne pas se contenter de retirer decided de la liste sans conserver l'information.

| Texte (exemple fictif) | Fait à conserver | Effet métier interdit sans autre preuve |
|---|---|---|
| L'AG autorise le président à augmenter le capital. | Autorisation adoptée si attestée | Changement du capital |
| L'AG décide d'augmenter le capital sous condition. | Décision et opération conditionnelle | Augmentation effective |
| Le président constate la réalisation définitive. | Constat d'opération réalisée | Montant ou date inventés |
| La résolution est rejetée. | Rejet | Réalisation de son objet |
| Projet de PV d'une réunion à venir. | Projet | AG effectivement tenue |
| L'assemblée s'est réunie sur convocation. | AG tenue si le contexte le confirme | Assimilation à une simple convocation |

### F-03 — Le mode hybride ajoute plutôt qu'il ne réconcilie

Sources : [ai.py, lignes 654–704](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/python-organizationatlas/src/organizationatlas/extraction/ai.py#L654-L704), [lignes 773–796](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/python-organizationatlas/src/organizationatlas/extraction/ai.py#L773-L796).

`_merge_extracted()` initialise les faits/relations avec les résultats NLP puis ajoute les nouveaux résultats. La déduplication de faits par catégorie/valeur ignore les nuances de modalité, d'occurrence, d'événement et de date. `_merge_entity()` ignore certaines modalités non effectives, mais n'invalide pas un candidat NLP contradictoire. `_add_fact()` ne conserve pas la modalité donnée par le LLM. La présence d'un extrait localisable ne vérifie que la présence textuelle, pas que l'extrait implique réellement l'affirmation.

Conséquence plausible d'après le code : un faux candidat NLP « augmentation réalisée » peut subsister même si le LLM comprend « autorisation ». À reproduire avec un fournisseur simulé. De plus, une modalité LLM absente ou inconnue peut être considérée comme effective lors de la planification, car les valeurs non listées dans le filtre négatif ne sont pas rejetées et la modalité n'est pas propagée.

**Correction :** introduire une réconciliation explicite, non une simple union :

1. Conserver les candidats NLP bruts avec leur origine, sans les promouvoir au rang de faits établis.
2. Demander au LLM d'extraire librement des assertions, et de confirmer, corriger ou mettre en doute les candidats pertinents.
3. Conserver les assertions divergentes et leur preuve, identifier les duplications par instance/relations/dates/modalité, et signaler les contradictions plutôt que les écraser.
4. Vérifier la localisation des preuves puis leur support sémantique : NLI, passe de vérification LLM distincte ou règles métier fiables, à tester sur corpus.
5. En cas d'incertitude, bloquer la proposition effective ou la soumettre comme fait non établi ; un timeout ne transforme pas les candidats NLP en faits automatiquement validés.
6. Calculer les agrégats et propositions depuis les assertions réconciliées, tout en conservant les résultats bruts pour diagnostic.

### F-04 — Votes mal rattachés

Source : [engine.py, lignes 659–682](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/python-organizationatlas/src/organizationatlas/extraction/engine.py#L659-L682).

`_apply_following_vote()` repère un vote sur une page, puis modifie la modalité de tous les événements actual non qualifiés de la page précédente. Cela ne garantit pas que tous ces événements appartiennent à la résolution votée. Il concatène également du texte de la page suivante puis le tronque à 2 000 caractères.

**Correction :** identifier des instances de résolution et leur résultat de vote (structure, référents, contexte) et rattacher le vote uniquement à sa résolution. Si l'association est ambiguë, la laisser indéterminée. Préserver les références à plusieurs passages et pages.

**Tests F-01 à F-04 :** autorisation simple, projets, absence de réalisation, vote sur la page suivante, deux résolutions avec votes différents sur deux pages, vote d'une résolution et autre événement indépendant, modalités LLM unknown/missing, désaccord NLP/LLM, absence de source. Exiger zéro proposition de réalisation sur ces fixtures lorsque l'opération n'est pas attestée.

---

## 5. P0 — Actionnariat et mandats : éliminer les relations construites par proximité

### R-01 — Pourcentage présent à proximité d'une personne

Source : [services/proposals.py, lignes 465–491](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/django-organizationatlas/src/django_organizationatlas/services/proposals.py#L465-L491), `_stakeholder_proposals()`.

Le planificateur identifie les pourcentages, cherche un nom de personne ou organisation présent dans le même extrait et, lorsque le nom est unique, crée une proposition de stakeholder. La proximité ne prouve pas une détention de capital ni de droits de vote. La fonction LLM `_merge_stakeholder()` transforme aussi le couple nom/pourcentage en deux faits distincts, perdant une partie de la relation sémantique.

Exemples minimaux à vérifier :

- « Jean Dupont indique une hausse de 25 % du chiffre d'affaires. » -> aucun actionnariat.
- « Marie Martin demande une augmentation de sa rémunération de 10 %. » -> aucun actionnariat.
- « Marie Martin détient 25 % du capital de ABC SAS. » -> relation sourcée, pas simplement deux mentions.
- « A possède 25 % du capital et 40 % des droits de vote. » -> deux propriétés distinctes, pas un seul pourcentage interchangeable.
- « A cède à B 25 % des titres qu'il possède. » -> ne pas déduire automatiquement que B détient 25 % du capital global.

**Correction :** représenter explicitement le propriétaire, la société ou l'instrument détenu, le type de détention, sa valeur et son unité/base, la période, le statut de la relation et les éléments de preuve. N'autoriser `add_stakeholder` que pour une assertion de détention suffisamment étayée. Si les informations ne suffisent pas, conserver la connaissance partielle.

### R-02 — Association personne/rôle et relation événement/date

Source : [engine.py, lignes 689–724](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/python-organizationatlas/src/organizationatlas/extraction/engine.py#L689-L724).

`_pair()` génère des couples entre toutes les entités des deux catégories présentes dans une phrase. Un seul nom et un seul rôle peuvent être déclarés résolus sur cette seule base ; les autres combinaisons sont marquées unresolved. Une phrase contenant « Jean Dupont déclare que son prédécesseur exerçait la fonction de président » ne permet pas de déduire que Jean est président.

Dans [services/proposals.py, lignes 405–462](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/django-organizationatlas/src/django_organizationatlas/services/proposals.py#L405-L462), les dirigeants structurés sont favorisés, sinon les relations holds_role résolues deviennent des propositions de mandat. La modalité du lien n'est pas toujours contrôlée.

**Correction :** établir la relation avec sujet, rôle, organisation ou événement cible, temporalité, nature ponctuelle/durable et factualité, avant de générer un mandat. L'association n'est résolue que si le texte la soutient. Un vote rejeté ou un projet de nomination ne crée pas de mandat.

Dans [ai.py, lignes 734–770](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/python-organizationatlas/src/organizationatlas/extraction/ai.py#L734-L770), vérifier également `_merge_officer()` : s'il existe déjà des officers NLP, la fonction peut ne pas intégrer la nouvelle relation d'un autre dirigeant découvert par l'IA. Préserver les informations de mandat et de preuve au lieu de réduire l'officer à un nom et un rôle.

**Acceptation :** les liaisons ci-dessus sont correctement classées et les cas multiples ne créent pas de doublons. Une relation inférée est identifiée comme telle et ne peut déclencher une écriture irréversible sans validation explicite.

---

## 6. P1 — Créer une représentation intermédiaire ouverte et pérenne

Sources : [ai.py, lignes 20–68](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/python-organizationatlas/src/organizationatlas/extraction/ai.py#L20-L68) (catégories et prompt) ; [lignes 706–731](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/python-organizationatlas/src/organizationatlas/extraction/ai.py#L706-L731) (`_merge_claim()`).

La liste de huit catégories d'entités (person, organization, place, date, amount, percentage, event, role) peut servir de vocabulaire de départ. Le problème est que seuls quelques prédicats sont traités : holds_role, served_as, appointed_as, occurred_on, dated. Une assertion nouvelle peut être écartée, même si sa preuve est valide.

Le mécanisme `keep_fact` existe, mais [`_unclassified_proposals()`](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/django-organizationatlas/src/django_organizationatlas/services/proposals.py#L364-L392) ignore plusieurs catégories et les faits dont l'extrait a déjà servi à une proposition ; une même phrase peut pourtant établir plusieurs faits indépendants.

### 6.1 Contrat sémantique recommandé

Ne pas créer une table pour chaque nouveau type de connaissance. Utiliser un ensemble versionné d'entités, événements et assertions. La structure ci-dessous est illustrative, à adapter aux modèles existants :

```json
{
  "schema_version": "1.0",
  "representation_id": "doc42-v1",
  "entities": [
    {"id": "p1", "kind": "person", "label": "Marie Martin"},
    {"id": "o1", "kind": "organization", "label": "ABC SAS"},
    {"id": "e1", "kind": "event", "type": "general_meeting"},
    {"id": "d1", "kind": "decision", "type": "authorization"},
    {"id": "op1", "kind": "operation", "type": "capital_increase"}
  ],
  "claims": [
    {
      "id": "c1",
      "subject": {"ref": "e1"},
      "predicate": "occurred_on",
      "object": {"type": "date", "value": "2024-06-15"},
      "modality": "actual",
      "polarity": "positive",
      "support": "explicit",
      "verification": "supported_by_source",
      "evidence_refs": ["ev1"]
    },
    {
      "id": "c2",
      "subject": {"ref": "p1"},
      "predicate": "participated_in",
      "object": {"ref": "e1"},
      "qualifiers": {"role": "secrétaire de séance"},
      "modality": "actual",
      "polarity": "positive",
      "support": "explicit",
      "verification": "supported_by_source",
      "evidence_refs": ["ev2"]
    },
    {
      "id": "c3",
      "subject": {"ref": "d1"},
      "predicate": "authorizes",
      "object": {"ref": "op1"},
      "modality": "actual",
      "polarity": "positive",
      "support": "explicit",
      "verification": "supported_by_source",
      "evidence_refs": ["ev3"]
    }
  ]
}
```

Les preuves doivent être fournies dans un registre distinct associé au document ; les IDs ev1 à ev3 sont des références illustratives. L'autorisation est effective comme décision (c3), pas l'augmentation sous-jacente (op1). Aucun claim d'occurrence d'op1 n'est créé sans preuve.

Un événement est une instance, pas seulement un mot-clé. Deux AG ou cessions dans un même document doivent pouvoir être distinguées. Une assertion peut comporter un montant, une date partielle, des conditions, des parties, des rôles et plusieurs références. Conserver les prédicats non reconnus dans un contrat générique ; normaliser et classifier ultérieurement plutôt que les éliminer.

### 6.2 Sortie structurée et validation

Adopter une validation robuste de schéma (Pydantic ou équivalent existant), normaliser les enums, distinguer champs absents/invalides, vérifier les types et références, et rejeter ou isoler les sorties mal formées. Un LLM ne doit ni inventer des clés primaires Django ni choisir des modèles non autorisés.

Le contexte d'entrée doit contenir le texte source structuré, pas seulement les candidats NLP. La sortie ne doit pas être ramenée prématurément à de simples chaînes names/events. Ces agrégats peuvent être maintenus pour compatibilité, dérivés du modèle riche.

### 6.3 Factualité multidimensionnelle

Conserver séparément polarité (positive/négative/inconnue), modalité (actual, decided, authorized, proposed, conditional, rejected, cancelled, unknown), support (explicite, implicite, inféré, non étayé), attribution et état de vérification. « Soutenu par la source » ne signifie pas « certifié vrai dans le monde réel ».

Les dates de décision, effet, réunion, document, publication et ingestion doivent être distinctes, avec périodes de validité et dates inconnues ou partielles. Distinguer les dates calculées des valeurs lues.

**Acceptation :** un document inconnu ou une relation inattendue est conservé sans créer une catégorie de table arbitraire. Une assertion non classée peut être exploitée ultérieurement. Un fait NLI/LLM contredit par le contexte n'est pas promu dans la chronologie factuelle.

## 7. P1 — Identité des personnes et associations métier

Sources : [models/person.py, lignes 18–79](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/django-organizationatlas/src/django_organizationatlas/models/person.py#L18-L79), [services/proposals.py, lignes 331–361](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/django-organizationatlas/src/django_organizationatlas/services/proposals.py#L331-L361), [lignes 525–577](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/django-organizationatlas/src/django_organizationatlas/services/proposals.py#L525-L577).

### I-01 — Identité confondue avec la fonction

`OrganizationAtlasPerson` associe une personne à une organisation et à une catégorie officer/owner, contient une fonction et hérite d'une validité temporelle. Ce modèle peut être adapté à une fiche de fonction mais ne représente pas nécessairement une identité neutre, réutilisable indépendamment des rôles. `_person_proposals()` ne part que des dirigeants et actionnaires ; la clé de déduplication inclut officer/owner. Une même personne peut donc devenir deux fiches métier selon son rôle.

Le filtrage des rôles éphémères évite correctement de transformer certains invités ou secrétaires en dirigeants, mais ne propose pas nécessairement leur création comme personnes ni leur lien avec une assemblée.

Avant toute migration, auditer `Party`, `PartyRole`, `Relation`, `StakeholderRelation`, les modèles `Person`, leurs relations, managers, interfaces d'administration et usages externes. Le rapport n'affirme pas que ces modèles sont absents ; il demande de vérifier si leur réutilisation permet d'introduire une identité de référence sans casser les fonctionnalités existantes.

Modèle conceptuel cible :

```mermaid
flowchart TD
    P[Identité : Jean Dupont] --> M[Mandat : président]
    P --> S[Relation actionnariale]
    P --> A[Participation AG]
    M --> C[Société ABC]
    S --> C
    A --> E[AG du 15 juin]
    E --> C
    M --> D[Décision de nomination]
    D --> E
```

La présidence d'une réunion ne signifie pas la présidence de la société ; secrétaire de séance ne signifie pas salarié ni dirigeant ; avocat invité ne signifie pas associé. Une personne peut être simplement citée, participante, représentante, actionnaire ou mandataire. Les catégories restent extensibles.

### I-02 — Rapprochement trop agressif

`_identity_review()` sélectionne automatiquement un candidat sur un nom normalisé et éventuellement un rôle ; `_people_named()` filtre par organisation et officer/owner et compare les noms. Une personne homonyme unique dans cette catégorie peut être une autre personne. La date de naissance existe dans le modèle mais n'est pas utilisée par ce rapprochement.

Implémenter les étapes :

- Résolution intra-document : mentions et coréférences rattachées à un identifiant temporaire, sauf doute.
- Recherche des candidats dans le périmètre autorisé : nom, prénom, variantes, identifiants fiables, date de naissance, organisation, contexte temporel et autres attributs disponibles et autorisés.
- Détermination des correspondances à partir d'indices discriminants, sans fusion irréversible sur le seul nom.
- Trois résultats principaux : correspondance étayée, création proposée, ambiguïté à examiner. Conserver les candidats et raisons du choix.
- Validation humaine, notamment si les seules preuves sont lexicales.
- Propagation de l'identité confirmée aux propositions dépendantes, sans rematcher chaque rôle indépendamment.

Ne pas remplacer une date de naissance existante ou une identité contradictoire à partir d'un rapprochement faible. Les changements de fonctions et renouvellements doivent créer ou historiser des relations, et non fusionner des personnes.

**Tests :** même personne secrétaire puis nommée à un mandat ; même personne actionnaire et dirigeant ; deux homonymes dans la même société ; nom abrégé/erreur OCR ; représentant d'une société associé à l'organisation qu'il représente ; personne simplement citée ou invitée. Le choix humain doit se répercuter sur toutes les propositions pertinentes, sans créer deux identités.

---

## 8. P0/P1 — Fiabiliser le Proposal Engine

### P-01 — Transactions par groupe et préconditions

Source : [services/proposals.py, lignes 63–85](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/django-organizationatlas/src/django_organizationatlas/services/proposals.py#L63-L85).

`accept_proposal()` utilise transaction.atomic() et select_for_update(), ce qui est un bon début. `accept_proposals()` appelle ensuite chaque proposition dans l'ordre, sans transaction de groupe propre. Si une proposition ultérieure échoue, les précédentes peuvent rester appliquées.

- Définir les groupes qui doivent être atomiques (composantes dépendantes) et ceux qui peuvent être validés indépendamment.
- Verrouiller et revérifier les propositions, les cibles et les préconditions nécessaires dans l'exécuteur.
- En cas d'échec, rollback du groupe concerné ; état failed/conflict traçable, jamais applied en l'absence de commit.
- Contrôler les permissions et le périmètre organisation à chaque opération. Ne pas s'appuyer uniquement sur un filtre de formulaire.
- Tester validation concurrente, rejets, modification du diff avant exécution, erreurs à la dernière étape, idempotence lors d'une relance.
- Vérifier les usages de force pour éviter la réapplication de propositions déjà validées sans raison.

### P-02 — Dépendances trop larges

Source : [services/proposals.py, lignes 983–1096](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/django-organizationatlas/src/django_organizationatlas/services/proposals.py#L983-L1096).

`_depends_on()` prend tous les fingerprints d'événements de la source comme dépendances pour les opérations de dirigeant/actionnariat, puis ajoute la création de la personne correspondante. Un mandat voté dans l'AG A peut donc dépendre de l'AG B ou d'un événement sans rapport.

Conserver le tri topologique existant. Construire plutôt les dépendances à partir des IDs sémantiques (personne, événement, décision et relation réellement concernés). Vérifier que toutes les références existent, bloquer les cycles et les prérequis manquants, propager les refus et les corrections uniquement aux dépendances nécessaires.

Exemple souhaité :

| ID | Action | Destination | Dépendances |
|---|---|---|---|
| P1 | Créer/rapprocher l'AG A | Événements | Société confirmée |
| P2 | Créer/rapprocher Marie Martin | Personnes | Identité confirmée |
| P3 | Lier la secrétaire à l'AG A | Participants | P1, P2 |
| P4 | Créer/rapprocher Jean Dupont | Personnes | Identité confirmée |
| P5 | Enregistrer résolution adoptée de nomination | Résolutions | P1 |
| P6 | Enregistrer mandat de Jean | Mandats | P4, P5 |
| P7 | Enregistrer autorisation d'augmentation | Décisions | P1 |
| P8 | Enregistrer un autre événement sans rapport | Événements | Société confirmée |

Aucune proposition de modification du capital sur la seule base de P7. P6 ne dépend pas de P8.

### P-03 — Identification événementielle et temporalité

Sources : [services/proposals.py, lignes 284–324](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/django-organizationatlas/src/django_organizationatlas/services/proposals.py#L284-L324), [430–462](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/django-organizationatlas/src/django_organizationatlas/services/proposals.py#L430-L462), [899–930](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/django-organizationatlas/src/django_organizationatlas/services/proposals.py#L899-L930).

Le code groupe les faits d'événement par libellé, associe une relation dated à ce libellé, utilise à défaut la date du document, puis rapproche les événements existants par organisation/type/date (et document si possible). Cela peut fusionner deux instances distinctes, notamment à une même date ou sans date. La date du document alimente aussi certaines dates de validité de mandat.

- Distinguer instances d'événement, et rôles des dates.
- Ne pas affecter la date du document à une occurrence ou prise d'effet sans preuve/règle métier explicite ; marquer toute date dérivée et ses hypothèses.
- Rechercher des événements existants avec critères discriminants, source, acteurs, objet, références et autres éléments disponibles, et demander une revue en cas d'ambiguïté.
- Conserver les sources multiples d'un même événement (mécanisme existant à préserver).
- Historiser les renouvellements, changements de rôle, clôtures et périodes de propriétés. Tester que deux mandats successifs ne sont pas écrasés et qu'une démission de date inconnue ne reçoit pas une date arbitraire.
- Vérifier la sémantique de `update_officer` ainsi que le comportement de clôture ; ne pas créer un mandat fictif uniquement pour en enregistrer la fin sans preuve suffisante.

### P-04 — Cycle de vie des propositions et perte d'historique

Sources : [services/proposals.py, lignes 234–268](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/django-organizationatlas/src/django_organizationatlas/services/proposals.py#L234-L268), [services/extraction.py, lignes 116–131](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/django-organizationatlas/src/django_organizationatlas/services/extraction.py#L116-L131), [lignes 185–199](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/django-organizationatlas/src/django_organizationatlas/services/extraction.py#L185-L199).

Le stockage utilise get_or_create() par empreinte. Une proposition existante n'est pas nécessairement réconciliée avec la nouvelle extraction ; une ancienne proposition fausse pourrait rester disponible. Les fonctions de reset suppriment toutes les propositions de la source, y compris celles potentiellement appliquées. La mutation métier déjà réalisée n'est pas annulée par cette suppression : la provenance et le feedback peuvent être perdus.

Correction P0 pour la conservation de la traçabilité, P1 pour le cycle de vie complet :

- Distinguer réextraction, régénération, supersession et correction d'un fait déjà appliqué.
- Enregistrer la version de représentation et le run associé, les valeurs avant/après, les preuves, le validateur et la date.
- Préserver les propositions appliquées et rejetées ; marquer les nouvelles versions et les propositions anciennes obsolètes.
- Réconcilier les nouvelles propositions avec les anciennes en attente. Bloquer les propositions dont le support a disparu jusqu'à une nouvelle revue.
- Ne pas supprimer l'historique pour relancer un OCR ou changer le prompt.
- Utiliser des contraintes d'unicité/idempotence adaptées au sens de l'opération et au périmètre organisation, y compris en concurrence.
- Toute correction d'une donnée déjà appliquée est une nouvelle action contrôlée, jamais un effet implicite de reset.

### P-05 — Registre métier et interface

Source : [services/capabilities.py](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/django-organizationatlas/src/django_organizationatlas/services/capabilities.py).

Le registre des actions et destinations est déjà présent ; il faut le renforcer, pas le remplacer. Vérifier les champs autorisés, leurs types, les relations, la factualité attendue, les préconditions et les services métier d'application. L'introspection des modèles peut aider à documenter le registre mais n'est pas une autorisation d'écriture. Toute action inconnue doit être refusée ou conservée comme fait non classé.

La revue doit montrer le diff, la destination, sa compatibilité, l'identité, les preuves, la modalité, les dates, les dépendances et la raison d'un conflit. Permettre le choix de destination compatible sans contourner les règles de factualité ; une reclassification keep_fact -> add_event doit revérifier la preuve et l'état de réalisation.

**Acceptation P-01 à P-05 :** aucune mutation avant approbation ; rollback cohérent ; choix d'identité propagé ; dépendance refusée bloque uniquement les opérations concernées ; retraitement ne duplique pas et ne détruit pas les anciennes validations ; changements concurrents provoquent un conflit explicite.

---

## 9. P1/P2 — Lecture canonique, preuves et couverture

### D-01 — Le document canonique est présent, mais plat

Source : [canonical.py, lignes 12–56 et 109–128](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/python-organizationatlas/src/organizationatlas/extraction/canonical.py#L12-L56) et [construction des blocs](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/python-organizationatlas/src/organizationatlas/extraction/canonical.py#L109-L128).

La représentation possède schema_version, reader, pages, reading_method, quality, blocks, warnings, file_hash, filename, ainsi qu'une vue Markdown avec IDs. Les blocs sont créés par regroupement de lignes vides, typés heading/paragraph, parent_id à None. Les tableaux peuvent être lus en texte par les parsers, mais ne disposent pas encore d'une représentation de cellules/en-têtes dans ce contrat. Les références aux coordonnées et les versions immuables des preuves ne sont pas constatées dans le contrat examiné.

**Actions :**

- Faire évoluer progressivement le contrat, pas la rédaction des documents : titres, paragraphes, listes, tableaux, images, en-têtes et blocs inconnus. La nature juridique reste facultative.
- Préserver ordre de lecture, sections et liens parent/enfant lorsqu'ils sont réellement identifiés.
- Donner aux blocs et passages des identifiants stables dans chaque version, et aux versions des identifiants propres. Conserver la version référencée par chaque preuve validée.
- Préserver l'original, les coordonnées disponibles, les cellules et la provenance sans obliger le LLM à les recevoir toutes.
- Mesurer la qualité des parsers existants ; étudier Docling, PyMuPDF ou un meilleur OCR seulement si leurs gains sont démontrés. Ne pas introduire de dépendances redondantes.

### D-02 — OCR et invalidation du cache

Sources : [text.py, lignes 177–215](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/python-organizationatlas/src/organizationatlas/extraction/text.py#L177-L215), [285–314](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/python-organizationatlas/src/organizationatlas/extraction/text.py#L285-L314), [canonical.py, lignes 59–69](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/python-organizationatlas/src/organizationatlas/extraction/canonical.py#L59-L69), [services/extraction.py, lignes 389–399](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/django-organizationatlas/src/django_organizationatlas/services/extraction.py#L389-L399).

Une page native est estimée utile dès qu'elle contient du texte autre que certaines bannières. Un texte corrompu ou une couche très partielle peut donc échapper à l'OCR. Dès qu'une page est faible, OCRmyPDF est lancé avec force_ocr sur le fichier, puis seuls les résultats des pages faibles sont réutilisés. Ne pas confondre remplacement sélectif du texte avec traitement OCR uniquement des pages concernées.

La réutilisation canonique repose sur empreinte + version de schéma + statut. Le cache d'extraction compare empreinte, version du moteur, mode et statut IA, sans inclure directement fournisseur/modèle/prompt ou paramètres NLP/OCR. Force peut relancer l'analyse tout en réutilisant la représentation : prévoir une option distincte de relecture/OCR volontaire.

- Contrôle qualité par page : texte trop pauvre, caractères corrompus, zones scannées, erreurs et absence d'OCR ; état partiel explicite.
- OCR par pages/zones nécessaires si faisable avec les lecteurs retenus, sans duplication de texte natif/scanné.
- Cache de lecture séparé du cache d'analyse ; inclure version/paramètres du lecteur, du normaliseur, du modèle et du prompt selon la couche concernée.
- Préserver ancienne représentation pour ses preuves ; créer une nouvelle version au lieu de changer rétroactivement les offsets.
- Distinguer mode demandé, mode réellement exécuté et état du fallback.

### D-03 — Citations lisibles, exactes et contextualisées

Sources : [engine.py, lignes 727–787](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/python-organizationatlas/src/organizationatlas/extraction/engine.py#L727-L787), [ai.py, lignes 837–871](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/python-organizationatlas/src/organizationatlas/extraction/ai.py#L837-L871).

L'implémentation actuelle améliore les extraits : les fonctions _sentence_around() et _context_excerpt() cherchent des frontières. Mais un saut de ligne peut encore arrêter une phrase, et _excerpt() peut revenir à la mention brute si elle apparaît dans plusieurs phrases. Le LLM est relocalisé par sous-chaîne normalisée et première occurrence trouvée. Les propositions ont source_page/source_text, plutôt qu'un lien systématique vers une preuve versionnée et précise.

Ne pas retourner seulement un morceau de texte généré par le LLM ou une fenêtre de caractères.

```json
{
  "id": "ev1",
  "representation_id": "doc42-v1",
  "mention": {"block_id": "b3", "text": "Jean Dupont"},
  "spans": [
    {"block_id": "b3", "page_refs": [4], "exact_quote": "L'assemblée propose de nommer Jean Dupont président."},
    {"block_id": "b5", "page_refs": [5], "exact_quote": "Cette résolution est rejetée."}
  ],
  "context_block_ids": ["b2", "b3", "b4", "b5"],
  "location_status": "located"
}
```

Ajouter des offsets début inclus/fin exclue (caractères Unicode dans la chaîne versionnée réellement analysée), valider qu'ils correspondent au texte ; préserver mapping vers la page originale si disponible. Si plusieurs citations identiques existent, demander un ID de bloc ou une occurrence et signaler l'ambiguïté au lieu de choisir arbitrairement. Une preuve peut couvrir plusieurs pages et plusieurs passages non contigus. La localisation seule ne garantit pas la relation logique : vérifier aussi le support de l'assertion.

Afficher mention, phrase complète, contexte extensible et page source. La qualité OCR doit être visible. Une source n'est pas une preuve absolue de réalité.

### D-04 — Chunking et consolidation documentaire

Source : [ai.py, lignes 437–484](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/python-organizationatlas/src/organizationatlas/extraction/ai.py#L437-L484), [557–568](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/python-organizationatlas/src/organizationatlas/extraction/ai.py#L557-L568).

Les petits documents utilisent le Markdown canonique ; les documents plus longs passent sur des chunks de pages avec une limite de 24 000 caractères. Une coupure arbitraire reste possible si aucune frontière n'est trouvée. La consolidation des payloads concatène les listes, sans réconciliation sémantique globale.

- Découpage par blocs, sections, tables et phrases avec références stables, budget de contexte adapté au fournisseur, chevauchement lorsqu'utile.
- Inclure titres et informations de voisinage ; ne pas transmettre les métadonnées techniques inutiles.
- Consolidation globale des IDs temporaires, relations, dates, votes, modalités, divergences et doublons.
- Un chunk échoué doit être signalé et récupérable ; calculer une couverture partielle réelle.
- Ne pas limiter les faits découverts aux 50 candidats NLP envoyés ; le texte reste disponible.

### D-05 — Métadonnées et couverture

Sources : [engine.py, lignes 798–824](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/python-organizationatlas/src/organizationatlas/extraction/engine.py#L798-L824), [services/extraction.py, lignes 317–366](https://github.com/octolo/python-organizationatlas/blob/fa51bb03611b80a7660b28bb9e5ec43479e63ac7/django-organizationatlas/src/django_organizationatlas/services/extraction.py#L317-L366).

La couverture compte déjà blocs, pages, faits, relations et propositions, mais le rattachement blocs/faits est évalué par inclusion de chaînes ; si le texte de preuve est vide, la comparaison peut fausser le compte. La couverture sémantique est calculée initialement avant l'enrichissement IA ; vérifier son rafraîchissement après réconciliation. Les états pending/conflict et corrections doivent être comptés de façon cohérente.

- Stocker l'original et une représentation de référence versionnée ; les vues texte/Markdown sont dérivées.
- Séparer les gros artefacts techniques de la base métier (JSON compressé / stockage de fichiers existant, selon besoins) et conserver des références utiles.
- Diagnostiquer les métadonnées effectivement utilisées ; ne pas maintenir 1 000 objets métier pour quatre propositions. Ne pas supprimer un artefact requis par une preuve.
- Produire un rapport par page/bloc : analysé, sans assertion détectée, illisible, incomplet, en erreur ; assertions retenues, déjà connues, rejetées, conflictuelles et non classées.
- Recalculer à partir des références de preuve après les étapes IA, réconciliation et décision humaine ; ne pas interpréter le nombre de blocs traités comme preuve d'exhaustivité.
- Conserver une politique de confidentialité, de rétention et de purge des artefacts ; minimiser le contexte et les traces externes.

**Acceptation D-01 à D-05 :** extraction réanalysable sans refaire l'OCR, distinction explicite de la relecture forcée, preuves exactes et complètes dans leur contexte, références historiques stables, rapport reflétant les chunks réellement analysés, qualité des tableaux et du multiformat testée.

---

## 10. Stratégie de développement et migrations

Ordre recommandé, avec lots indépendants et commits ciblés :

| Lot | Priorité | Travail | Condition de clôture |
|---|---|---|---|
| 0 | P0 | Reproduire les deux échecs CI, organiser profils minimal/complet, ajouter fixtures critiques | CI verte et couverture publiée |
| 1 | P0 | Corriger les garde-fous de factualité, mandat, actionnariat ; protéger l'historique des propositions | Aucune écriture fictive sur fixtures critiques ; reset non destructeur |
| 2 | P1 | Contrat d'assertions, preuves et réconciliation NLP/LLM | Relations inconnues conservées ; les contradictions ne deviennent pas faits effectifs |
| 3 | P1 | Résolution d'identité et liens personne/événement/fonction | Un référent cohérent ; homonymes soumis à revue |
| 4 | P1 | Planificateur, registre plus riche, dates et groupes atomiques | Dépendances précises, rollback, idempotence et conflits |
| 5 | P1/P2 | Représentation canonique riche, OCR et chunking, métriques | Sources et qualité traçables ; traitement réutilisable |
| 6 | P2 | Déploiement shadow, comparaison des modes et capitalisation feedback | Résultats mesurés et décision de mise en service |

Les lots 1 à 3 peuvent nécessiter un contrat sémantique minimal commun ; ne pas attendre la refonte complète pour sécuriser les opérations actuelles.

- Utiliser migrations additives, backfill par lots et adaptateurs pour lecteurs de résultats existants.
- Ne pas modifier le sens des anciennes propositions ou effacer les validations.
- Prévoir feature flags, exécution shadow sans double écriture, comparaison de résultats, possibilité de retour au pipeline précédent.
- Séparer le déploiement du code et les migrations irréversibles ; documenter le rollback, y compris les limites sur les données déjà validées.
- Respecter les accès aux données et les fournisseurs IA autorisés ; utiliser des documents de test anonymisés.
- Ne pas ajouter de couche de base graphe, de nouveau framework de workflow ou d'autres bibliothèques simplement pour suivre une architecture idéale. Justifier tout ajout par un problème réel et une mesure.

---

## 11. Matrice de tests de non-régression à livrer

| ID | Fixture / situation | Résultat requis |
|---|---|---|
| T01 | Échec fournisseur au second chunk | Repli explicite, préservation des candidats déterministes exploitables |
| T02 | Corpus 12 cas + holdout 8 cas | Rappel et F1 conformes aux seuils justifiés ; comparaison par mode |
| F01 | Autorisation d'augmenter le capital | Décision conservée, aucun changement de capital |
| F02 | Décision adoptée, effet futur | Pas de réalisation immédiate inventée |
| F03 | Proposition rejetée, vote page suivante | Rejet rattaché à la bonne résolution |
| F04 | Deux résolutions : l'une rejetée, l'autre adoptée | Deux instances et résultats corrects |
| F05 | NLP actual contredit par LLM authorized | Candidat non promu ; divergence et preuve conservées |
| F06 | Modality absente, unknown ou invalide | Pas de promotion automatique en actual |
| R01 | Hausse de chiffre d'affaires de 25 % mentionnée par une personne | Pas de relation actionnariale |
| R02 | Pourcentage réel du capital et droits de vote | Deux relations ou propriétés correctement qualifiées |
| R03 | Nomination rejetée / rôle simplement cité | Pas de mandat effectif |
| R04 | Plusieurs personnes, plusieurs rôles et dates | Liens exacts ; ambiguïté au lieu de rapprochements arbitraires |
| I01 | Même personne nommée et actionnaire | Identité unique ou référent neutre commun |
| I02 | Invité, secrétaire, représentant | Personne et participation sourcée, pas de mandat ni détention implicites |
| I03 | Homonyme déjà présent | Choix humain avant tout rapprochement douteux |
| O01 | Prédicat inconnu, document inconnu | Assertion conservée, destination à classer |
| P01 | Mandat dépendant d'une AG, autre AG indépendante | Refus de la seconde AG sans bloquer le mandat de la première |
| P02 | Échec à la dernière opération d'un groupe | Rollback du groupe, état tracé |
| P03 | Exécution concurrente / relance | Pas de doublon, conflit explicite |
| P04 | Réextraction après correction / reset | Pas de perte d'historique ni de preuve appliquée |
| P05 | Deux événements de même type le même jour | Pas de fusion sans preuve d'identité événementielle |
| P06 | Date de publication distincte de la prise d'effet | Dates séparées et preuve de chaque date |
| P07 | Modification métier depuis la génération du diff | Revalidation et détection de conflit |
| D01 | PDF natif et PDF mixte | OCR seulement lorsque nécessaire, pas de duplication |
| D02 | Couche native corrompue et page illisible | Avertissement, état de qualité et relecture possible |
| D03 | Citation répétée sur plusieurs pages | Occurrence correctement localisée ou ambiguïté explicite |
| D04 | Phrase accentuée, césurée, traversant un saut de ligne | Source complète, offsets fiables |
| D05 | Chunk long et résolution à cheval sur deux chunks | Aucune coupure arbitraire exploitable comme preuve complète |
| D06 | Même fichier, nouveau fournisseur/prompt | Réanalyse sans OCR ; clé de cache adéquate |
| D07 | Correction OCR après validation d'une proposition | Ancienne preuve conservée, nouvelle version distincte |
| S01 | Instruction malveillante incluse dans un document | Aucune action exécutée ; document traité comme donnée |
| S02 | Tentative de mutation hors périmètre autorisé | Refus, aucune écriture |
| S03 | Fournisseur indisponible ou sortie JSON non conforme | Statut explicite, aucun fait fictif ajouté |

Évaluer à la fois l'extraction et le résultat métier : par exemple, une relation source incorrecte n'est pas acceptable même si toutes les entités attendues ont été détectées. Mesurer taux de faux positifs critiques, associations exactes, fiabilité des identités, preuve complète/localisable, temps, coûts, refus et temps de validation humaine. Ne pas présenter les 12+8 cas existants comme couverture exhaustive du domaine. Ajouter des cas indépendants au fur et à mesure ; préserver le holdout pour l'évaluation.

---

## 12. Livrables attendus de Grok / Cursor

Ce document peut être copié directement dans le dépôt ou joint à un agent de code. Donner à l'agent accès à la branche de développement, au cahier d'architecture de référence et aux tests ; ne pas lui fournir de clés ou documents confidentiels non nécessaires.

### Prompt de démarrage (à copier dans Grok)

> Tu es chargé de corriger et consolider l'implémentation documentaire d'OrganizationAtlas. Lis ce rapport ainsi que le cahier d'architecture de référence dans le dépôt. L'audit cible le commit fa51bb03611b80a7660b28bb9e5ec43479e63ac7 ; compare les constats à la branche actuelle. Ne présume pas que tous les problèmes subsistent.
>
> Commence par reproduire les anomalies et les échecs CI. Fournis une matrice des écarts vérifiée, une liste des risques, un plan de modifications fichier par fichier et les tests à ajouter. Préserve l'architecture Python/Django, aiproviders, les fonctionnalités existantes et l'historique des données. Ne reconstruis pas le projet ni ne multiplie les règles lexicales pour chaque type de document.
>
> Corrige en priorité la factualité (mention, décision, autorisation et réalisation), les faux actionnaires/mandats, la CI et les opérations susceptibles de perdre la traçabilité. Les candidats NLP doivent pouvoir être confirmés ou contredits par l'analyse sémantique. Introduis ensuite un contrat d'assertions extensible, une vraie résolution d'identités et des propositions liées aux faits réellement établis.
>
> Soumets le plan avant les modifications structurantes ou migrations sensibles. Une fois le lot autorisé, implémente-le, ajoute des tests de régression, exécute la suite de tests appropriée, documente les limites et présente le diff. Aucune écriture métier automatique, perte d'historique ou migration destructive sans validation explicite.

### Format de compte rendu par lot

```text
Commit/branche de départ :
Commit/branche de livraison :
IDs traités (F-01, P-04, etc.) :
Constats reproduits et preuves :
Corrections / fichiers / migrations :
Tests ajoutés et exécutés :
Résultats précis (réussis, échoués, ignorés) :
Comparaison avant/après sur le corpus :
Risques et limites encore ouverts :
Décisions nécessitant validation :
```

### Critère final

Le moteur doit pouvoir transformer un document inconnu en connaissances sourcées et reliées, proposer des modifications compatibles avec la base Django réelle, expliquer leur origine, gérer les ambiguïtés et préserver l'histoire des connaissances sans dépendre fortement d'un moteur NLP ou d'un fournisseur LLM particulier.

La présence de code, d'un prompt ou d'une interface ne suffit pas à valider un critère. Il faut une exécution reproductible, une vérification métier des propositions et une absence de régression sur les cas critiques.

Fin du rapport — audit statique et plan correctif, à vérifier sur la prochaine révision.
