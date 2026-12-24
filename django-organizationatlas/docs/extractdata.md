# Moteur d'extraction documentaire – Django

## 1. Présentation du projet

Ce module a pour objectif de mettre en place un moteur d'extraction automatique d'informations à partir de documents, sans recours à l'intelligence artificielle générative.

Il doit permettre d'identifier, structurer, normaliser et stocker des informations importantes issues de documents hétérogènes.

Le système doit être :
- Pérenne et indépendant des API d'IA externes.
- Déterministe et reproductible.
- Modulaire et facilement maintenable.
- Capable de traiter plusieurs millions de documents.
- Intégrable nativement dans une application Django existante.
- Traçable : chaque information extraite doit pouvoir être reliée à sa source originale.

## 2. Informations à extraire

Le moteur doit prioritairement identifier les catégories suivantes :

| Catégorie | Informations recherchées |
|---|---|
| Chiffres | Montants, pourcentages, quantités, statistiques, volumes |
| Événements | Décisions, annonces, signatures, nominations, acquisitions, incidents |
| Personnes | Nom, prénom, identité |
| Rôles | Fonction, responsabilité, qualité, titre |
| Dates | Date exacte, période, échéance |
| Lieux | Ville, pays, région, adresse |
| Organisations | Entreprises, institutions, associations, administrations |

Les informations doivent être contextualisées.

Exemple :

« Jean Dupont, directeur général, a annoncé le 15 septembre 2025 à Paris un investissement de 2,5 millions d'euros. »

Résultat attendu :

- Personne : Jean Dupont
- Rôle : Directeur général
- Événement : Annonce d'un investissement
- Date : 15/09/2025
- Lieu : Paris
- Montant : 2 500 000 EUR
- Source : document original
- Extrait : phrase contenant les informations

## 3. Principes techniques

Le système repose sur deux niveaux d'extraction complémentaires.

### 3.1 Extraction déterministe (socle principal)

Utilisation de règles explicites et reproductibles :

- Expressions régulières.
- Dictionnaires de mots-clés.
- Référentiels de fonctions.
- Référentiels géographiques.
- Formats de dates.
- Formats monétaires.
- Règles contextuelles.
- Grammaires et règles de proximité entre les informations.

Cette approche constitue le socle obligatoire du système.

### 3.2 NLP statistique facultatif

Possibilité d'intégrer spaCy pour améliorer l'identification des entités dans les documents hétérogènes.

Utilisations possibles :

- Reconnaissance des personnes.
- Reconnaissance des organisations.
- Reconnaissance des lieux.
- Identification de certaines relations linguistiques.

Les modèles doivent fonctionner localement, sans transmission des documents à un service externe.

### 3.3 Service d'IA générative facultatif

Le moteur déterministe reste le socle obligatoire. Un service d'IA peut être activé pour améliorer l'extraction et le résumé des documents. Il n'est jamais requis.

La lecture produit une représentation canonique versionnée (pages, blocs, méthode de lecture). Cette représentation est conservée dans `search_data` et réutilisée pour retraiter un document sans relire le fichier ni relancer l'OCR. Les PDF mixtes conservent le texte natif fiable et n'appliquent l'OCR qu'aux pages insuffisantes. Les citations reprennent la phrase source complète. Une autorisation ou un projet n'est pas proposé comme événement réalisé.

Les propositions rapprochent les personnes déjà connues dans l'organisation. Deux homonymes laissent l'identité ambiguë jusqu'au choix d'une personne dans l'admin. Une même personne produit une seule proposition de fiche, puis les mandats correspondants. Une proposition peut être rejetée avec un motif, sans écriture métier. La destination peut être changée parmi les capacités compatibles. Les faits sans destination métier restent des propositions non classées. Les mandats et participations d'un document dépendent de la personne et de l'événement proposés : un rejet bloque les propositions dépendantes. Un second document peut rattacher une source à un événement déjà connu. L'admin affiche la destination, le diff, les dépendances, le lien vers l'original à la page source et le rapport de couverture. `extract_documents --limit` et `--offset` retraitent les documents par lots. `ORGANIZATIONATLAS_EXTRACTION_SHADOW = True` enregistre un résultat candidat dans `search_data["shadow"]` sans créer de propositions ni remplacer l'extraction live. Une erreur shadow est conservée dans ce même bloc et n'altère pas le résultat live. `--force` relance l'analyse, réutilise la représentation canonique sauf relecture, et conserve les propositions appliquées ou rejetées. Le cache d'extraction est découpé par étage : représentation canonique, candidats NLP, analyse LLM et planification. Il tient compte du fichier, des versions moteur/règles/schéma, du mode, du fournisseur, du modèle réellement résolu et de l'empreinte du prompt. Un changement de planificateur relance seulement les propositions, sans relire le document.

- Activation explicite : `ORGANIZATIONATLAS_AI_ENABLED = True` côté Django, ou `ORGANIZATIONATLAS_AI_ENABLED=1` hors Django.
- Modes comparables : `ORGANIZATIONATLAS_EXTRACTION_MODE` vaut `nlp_only`, `llm_only` ou `hybrid`. Sans mode explicite, l’activation de l’IA utilise `hybrid`. Chaque résultat conserve le mode et des métriques d’exécution.
- Implémentation : bibliothèque `python-aiproviders` (`aiproviders`), extra optionnel `ai`.
- Suivi Django : `django-aiproviders` enregistre chaque appel, le fournisseur, le modèle et les tokens dans `Handle`.
- Fournisseur interchangeable via `ORGANIZATIONATLAS_AI_PROVIDER`.
- Aucun envoi de document tant que le service n'est pas activé et qu'un fournisseur n'est pas configuré.
- Les documents courts partent en un seul appel. Les documents longs sont découpés aux pages, paragraphes ou phrases, analysés par parties, puis consolidés.
- En cas d'absence, d'erreur ou de réponse invalide, le résultat déterministe est conservé.
- Les propositions restent soumises à validation humaine. L'IA n'écrit pas directement dans les modèles métier.
- Une citation IA n'est fusionnée que si elle est retrouvée dans le texte source.
- Une autorisation, un projet ou une résolution rejetée n'est pas transformé en opération réalisée.
- Les refus, changements de destination et choix d'identité déjà revus peuvent être envoyés au modèle comme exemples compacts, sans citation source.

Aucune IA générative n'est nécessaire au fonctionnement du système.

## 4. Architecture technique

Technologies recommandées :

| Composant | Technologie | Fonction |
|---|---|---|
| Application | Django | Gestion applicative |
| Base de données | PostgreSQL | Stockage structuré |
| Traitement asynchrone | Celery | Exécution des traitements |
| File de tâches | RabbitMQ ou Redis | Répartition des traitements |
| Extraction documentaire | Apache Tika | Extraction du texte et métadonnées |
| OCR | Tesseract | Documents scannés |
| Dates | dateparser | Normalisation des dates |
| Extraction | Regex / règles Python | Identification des informations |
| NLP facultatif | spaCy | Reconnaissance statistique d'entités |

Le choix des dépendances doit rester limité. Chaque bibliothèque doit répondre à un besoin précis.

## 5. Organisation du code Django

Créer une application dédiée nommée `extraction`.

Structure recommandée :

```text
project/
│
├── documents/
│   ├── models.py
│   ├── views.py
│   └── services.py
│
├── extraction/
│   ├── models.py
│   ├── engine.py
│   ├── rules.py
│   ├── patterns.py
│   ├── normalizers.py
│   ├── validators.py
│   ├── associations.py
│   ├── processors.py
│   ├── tasks.py
│   └── registry.py
│
├── entities/
│   ├── models.py
│   ├── persons.py
│   ├── organizations.py
│   ├── events.py
│   └── locations.py
│
└── core/
    └── settings.py
```

Les règles d'extraction doivent être centralisées et indépendantes des vues Django.

L'ajout d'une nouvelle règle ne doit pas nécessiter de modifier le moteur principal.

## 6. Pipeline de traitement

Chaque document doit suivre un pipeline standardisé.

### Étape 1 : ingestion

- Réception du document.
- Identification du format.
- Calcul d'une empreinte SHA-256.
- Vérification des doublons.
- Enregistrement des métadonnées.
- Création d'une tâche de traitement.

### Étape 2 : extraction du texte

- Extraction native via Apache Tika.
- Conservation de la structure documentaire lorsque possible.
- Identification des pages.
- Détection des documents nécessitant un OCR.
- Application de Tesseract si nécessaire.

### Étape 3 : segmentation

Découpage du document en unités exploitables :

- Pages.
- Paragraphes.
- Phrases.
- Tableaux lorsque leur structure est accessible.

Chaque segment conserve son emplacement d'origine.

### Étape 4 : extraction des entités

Application des règles :

- Identification des montants.
- Identification des dates.
- Identification des noms.
- Identification des rôles.
- Identification des lieux.
- Identification des organisations.
- Identification des événements.

### Étape 5 : association contextuelle

Les entités identifiées doivent être reliées entre elles.

Exemple :

Un montant doit être associé à un événement uniquement lorsque les règles contextuelles permettent de justifier cette relation.

Les associations ambiguës doivent être conservées comme non résolues plutôt que forcées.

### Étape 6 : normalisation

- Conversion des montants.
- Normalisation des devises.
- Uniformisation des dates.
- Nettoyage des noms.
- Normalisation des lieux.
- Détection des doublons d'entités.

### Étape 7 : validation et stockage

- Contrôle de cohérence.
- Vérification des associations.
- Conservation des extraits originaux.
- Enregistrement dans PostgreSQL.
- Historisation des règles utilisées.

## 7. Modèle de données

Prévoir les entités suivantes :

### Document

- id
- filename
- file_hash
- file_path
- document_type
- extraction_status
- created_at
- processed_at

### Person

- id
- firstname
- lastname
- normalized_name

### Organization

- id
- name
- normalized_name
- organization_type

### Event

- id
- event_type
- description
- event_date
- location_id

### ExtractedFact

- id
- document_id
- entity_type
- entity_id
- value
- normalized_value
- source_page
- source_text
- extraction_rule
- confidence
- validation_status

### Relation

- id
- source_entity
- target_entity
- relation_type
- source_document
- source_text
- validation_status

Les données extraites doivent être distinctes des données normalisées.

Une information brute ne doit jamais être écrasée par sa version normalisée.

## 8. Moteur de règles

Le moteur doit fonctionner sur un système de règles enregistrées dans un registre central.

Exemple conceptuel :

```python
RULES = [
    {
        "name": "financial_amount",
        "category": "amount",
        "pattern": r"\d+(?:[,.]\d+)?\s*(?:millions?|€|EUR)",
        "enabled": True,
    },
    {
        "name": "percentage",
        "category": "percentage",
        "pattern": r"\d+(?:[,.]\d+)?\s*%",
        "enabled": True,
    },
]
```

Chaque règle doit disposer de :

- Un identifiant unique.
- Une catégorie.
- Une version.
- Un motif ou une logique de traitement.
- Des paramètres contextuels.
- Un statut actif/inactif.
- Des tests unitaires.
- Une documentation.

Le moteur doit pouvoir exécuter les règles sans modifier son code central.

## 9. Performance et montée en charge

Le système doit être conçu pour évoluer progressivement vers plusieurs millions de documents.

Principes obligatoires :

- Traitement asynchrone avec Celery.
- Traitement par lots.
- Limitation de la mémoire consommée par document.
- Extraction indépendante par document.
- Reprise après erreur.
- Gestion des tâches échouées.
- Idempotence des traitements.
- Indexation PostgreSQL.
- Partitionnement des tables volumineuses lorsque nécessaire.
- Possibilité de multiplier les workers.
- Archivage des documents originaux.

Éviter le chargement simultané de plusieurs milliers de documents en mémoire.

Prévoir des statistiques de traitement :
- Documents reçus.
- Documents traités.
- Documents en erreur.
- Temps moyen par document.
- Nombre d'informations extraites.
- Taux de validation.
- Taux de doublons.

## 10. Traçabilité et auditabilité

Chaque information extraite doit être vérifiable.

Il faut conserver :

- Le document source.
- La page d'origine.
- L'extrait textuel.
- La règle utilisée.
- La version de la règle.
- La date d'extraction.
- Le résultat brut.
- Le résultat normalisé.
- Le statut de validation.

Une nouvelle version du moteur ne doit pas détruire les résultats des précédents traitements.

Prévoir un mécanisme de réexécution des règles sur les documents existants.

La représentation canonique, les claims et les preuves restent dans `search_data` pour justifier une décision. Les traces IA restent dans les Handles django-aiproviders lorsqu'ils sont disponibles. Les journaux applicatifs ne doivent pas recopier le texte complet d'un PV. Une remise à zéro d'extraction conserve la représentation et les preuves utiles à l'historique appliqué ou rejeté.

## 11. Tests et qualité

Prévoir :

- Tests unitaires de chaque règle.
- Tests sur des documents représentatifs.
- Tests de non-régression.
- Tests de performance.
- Tests sur les documents mal formés.
- Tests sur les documents scannés.
- Tests de déduplication.
- Tests de reprise après erreur.

Constituer un corpus de référence contenant des documents annotés manuellement.
Un premier corpus anonymisé est dans `python-organizationatlas/tests/corpus/`.

Mesurer séparément :
- La précision des extractions.
- Le rappel des informations.
- La qualité des associations entre entités.

## 12. Sécurité

- Traitement local des documents par défaut.
- Aucun envoi vers une API externe d'IA tant que le service optionnel n'est pas activé.
- Contrôle des types MIME.
- Limitation des tailles de fichiers.
- Protection contre les fichiers malveillants.
- Gestion des droits d'accès.
- Journalisation des opérations.
- Sauvegardes PostgreSQL.
- Conservation sécurisée des documents sources.

## 13. Contraintes de développement

Le développement doit respecter les principes suivants :

1. Ne pas multiplier les scripts Python indépendants.
2. Centraliser les règles d'extraction.
3. Ne pas intégrer de logique métier dans les vues Django.
4. Utiliser les tâches asynchrones pour les traitements longs.
5. Séparer extraction brute, normalisation et association.
6. Conserver systématiquement la provenance des informations.
7. Prévoir le versionnement des règles.
8. Ne pas imposer spaCy au fonctionnement de base.
9. L'IA générative reste optionnelle et désactivée par défaut.
10. Favoriser les composants open source et les formats standards.
11. Documenter les dépendances et leurs versions.
12. Concevoir le système pour permettre l'ajout de nouvelles catégories d'extraction sans réécriture.

## 14. Phasage recommandé

### Phase 1 — Socle documentaire

- Création de l'application Django.
- Modèles documentaires.
- Intégration Apache Tika.
- Extraction du texte.
- Gestion des pages et métadonnées.

### Phase 2 — Extraction déterministe

- Montants.
- Pourcentages.
- Dates.
- Noms.
- Fonctions.
- Lieux.
- Organisations.

### Phase 3 — Associations

- Identification des événements.
- Association des personnes et rôles.
- Association des chiffres aux événements.
- Gestion des relations.
- Gestion des ambiguïtés.

### Phase 4 — Industrialisation

- Celery et file de tâches.
- Traitement par lots.
- Gestion des erreurs.
- Monitoring.
- Optimisation PostgreSQL.

### Phase 5 — Amélioration facultative

- Intégration spaCy.
- Enrichissement des référentiels.
- Amélioration des règles contextuelles.
- Comparaison des performances entre règles et NLP statistique.

## 15. Résultat attendu

À terme, le système doit permettre de déposer un grand volume de documents dans l'application Django et de produire automatiquement une base de données structurée contenant :

- Les personnes.
- Leurs fonctions.
- Les organisations.
- Les événements.
- Les dates.
- Les lieux.
- Les chiffres importants.
- Les relations entre ces informations.

Chaque information doit être reliée à son document source et à son extrait original.

**Le moteur doit rester autonome, déterministe, auditable et extensible. L'IA générative peut l'améliorer, sans jamais devenir un prérequis.**
