# Plan d'intégration — Extraction documentaire, connaissances et propositions Django

**Document de travail à transmettre à Cursor, Grok ou à un agent de développement disposant du dépôt de l'application.**

## 0. Mission donnée à l'agent de développement

L'application Django dispose déjà d'un pipeline d'extraction documentaire et d'un mécanisme de propositions d'extraction (`ExtractionProposal`, ou équivalent à confirmer dans le dépôt). L'objectif est de le faire évoluer vers un moteur générique d'enrichissement des données métier, et non de réécrire systématiquement tout l'existant.

**Commencer par auditer le code réellement présent.** Ce document décrit une architecture cible et des exigences fonctionnelles, pas une description vérifiée de l'application actuelle. Les noms de classes, chemins, bibliothèques et modèles cités sont indicatifs. Si une fonctionnalité existe déjà, la conserver ou l'adapter plutôt que la dupliquer.

L'agent doit :

1. Lire les instructions du dépôt, les modèles Django, migrations, services, tâches asynchrones, vues, API, templates, tests, dépendances et configurations du pipeline.
2. Reconstituer le flux actuel, du dépôt d'un document à l'application d'une proposition validée.
3. Comparer ce flux à chaque exigence de ce document, avec références précises aux fichiers et symboles existants.
4. Identifier les causes possibles des faux positifs, des mauvaises associations, des extraits de source tronqués et de la prolifération de métadonnées. Confirmer les causes par des tests ou traces réelles, sans les présumer.
5. Présenter un plan d'intégration par étapes, avec alternatives, réutilisation de l'existant, risques, migrations, tests et priorités.
6. Lorsque l'implémentation est autorisée, développer par lots testables et rétrocompatibles, avec un mécanisme de retour arrière.

Ne pas installer une collection de nouvelles bibliothèques sans justification mesurable. Ne pas remplacer un modèle métier existant, envoyer de documents confidentiels à un service externe, appliquer des migrations destructrices, ni modifier les données de production sans autorisation explicite. Pour un premier passage, livrer l'audit et le plan adapté au dépôt avant d'engager les changements structurants.

---

## 1. Objectif fonctionnel

Construire un système capable de lire des documents hétérogènes (PDF natifs, PDF scannés ou mixtes, images, documents bureautiques, annonces légales, contrats, statuts, PV d'assemblée générale, etc.), d'en découvrir des connaissances, de les associer entre elles et de proposer leur intégration dans les modèles métier Django existants.

Le système doit notamment pouvoir :

- Identifier des personnes physiques, organisations, dates, montants, identifiants, lieux, documents et autres entités.
- Détecter les événements, décisions, résolutions, nominations, mandats, cessions, changements d'état, autorisations, obligations et autres faits, y compris des catégories non prévues à l'avance.
- Distinguer une information effectivement affirmée d'une proposition, hypothèse, autorisation, condition, décision non encore exécutée, négation ou information rapportée.
- Associer plusieurs connaissances à une même personne, organisation, événement ou opération.
- Rechercher les entités et événements déjà connus de la base, détecter les doublons et préparer leur enrichissement.
- Produire des propositions de création, rapprochement, modification, association, historisation, clôture, ajout de source ou signalement de conflit.
- Suggérer à l'utilisateur une destination métier compréhensible (fiche personne, événements de la société, mandats, résolutions, actionnariat, etc.).
- Conserver une preuve documentaire vérifiable pour chaque donnée.
- Permettre une validation, modification ou un refus humain avant les écritures métier.
- Conserver les connaissances pertinentes qui n'ont pas encore de modèle de destination.

Le système n'a pas vocation à assurer une exhaustivité ou une vérité absolue. Il doit savoir s'abstenir, expliciter ses incertitudes et présenter les éléments nécessaires à la vérification humaine. La précision des propositions factuelles est prioritaire, sans ignorer la mesure du rappel.

### Exemple fondateur

Un PV indique : « L'assemblée générale autorise le président à procéder à une augmentation de capital. »

Le fait attesté est l'octroi d'une autorisation, si son adoption est confirmée. L'augmentation elle-même est seulement autorisée : sa réalisation n'est pas établie par ce passage. Le moteur peut proposer d'enregistrer l'autorisation ou la résolution correspondante, mais ne doit pas proposer d'augmenter le capital social ni créer un événement d'augmentation effective sur cette seule base.

---

## 2. Principes d'architecture

1. **Entrée ouverte, sortie contrôlée** : ne pas exiger une liste exhaustive de types de documents, faits ou événements. En revanche, limiter les écritures aux capacités métier explicitement autorisées.
2. **Lecture indépendante de l'analyse** : extraire, normaliser et versionner le contenu avant toute extraction sémantique.
3. **Texte source toujours disponible** : les candidats produits par le NLP assistent l'analyse, mais ne limitent pas les informations que le LLM peut découvrir.
4. **IA interchangeable et facultative selon les modes** : pas de dépendance de l'ORM, de l'interface ou des propositions à un fournisseur de modèles.
5. **Preuves d'abord** : une affirmation est accompagnée d'une provenance vérifiable ; l'incertitude est conservée.
6. **Séparation entre faits et opérations** : une connaissance ne constitue pas automatiquement une instruction d'écriture.
7. **Réconciliation et temporalité** : ne pas écraser une donnée existante sans comprendre à quelle période elle appartient.
8. **Validation humaine et traçabilité** : les modifications sont prévisualisées, contrôlées et auditées.
9. **Simplicité et mesure** : privilégier les composants existants et démontrer la valeur des traitements supplémentaires avant de les généraliser.

### Architecture cible

```mermaid
flowchart TD
    A[Document original] --> B[Document Engine]
    B --> C[Document canonique versionné]
    B --> T[Artefacts techniques]
    C --> D[NLP facultatif : candidats]
    C --> E[Contexte d'analyse]
    D --> E
    E --> F[Knowledge Engine : NLP / LLM]
    F --> G[Entités, faits, relations, preuves]
    C --> H[Vérification factuelle]
    G --> H
    H --> I[Assemblage et résolution des identités]
    J[Base Django existante] --> I
    I --> K[Proposal Engine : diff et dépendances]
    L[Registre des capacités métier] --> K
    K --> M[ExtractionProposal]
    M --> N[Validation humaine]
    N --> O[Exécuteur déterministe]
    O --> J
    N --> P[Corrections et corpus d'évaluation]
```

Les trois moteurs principaux doivent avoir des contrats indépendants. Cela permet de relancer uniquement l'analyse ou le planificateur de propositions sans refaire l'OCR.

---

## 3. Document Engine — lecture et normalisation

### 3.1 Lecture universelle

Détecter le format technique (MIME, signature du fichier), sans le confondre avec la catégorie juridique du document. La nature du document (PV, projet de PV, convocation, annonce, etc.) est une connaissance facultative, déductible ultérieurement et éventuellement inconnue.

| Entrée | Traitement envisagé |
|---|---|
| PDF natif | Extraction de la couche texte et de la mise en page |
| PDF scanné | OCR, de préférence par page |
| PDF mixte | Extraction native lorsque fiable et OCR des pages/zones qui le nécessitent |
| PDF avec texte défectueux | Détection de qualité puis OCR de secours |
| Image | OCR avec correction d'orientation si nécessaire |
| Word / HTML | Parsing natif préservant la structure |
| Excel et tableaux | Extraction structurée des cellules et en-têtes |
| Format non pris en charge | Statut explicite, sans présenter une extraction vide comme un succès |

Ne pas faire systématiquement de l'OCR sur une couche texte valide. Éviter les doublons entre texte natif et texte OCR. Conserver les pages non lisibles, erreurs, avertissements et indicateurs de qualité. Les signatures, cachets, écriture manuscrite, cases cochées, texte barré, organigrammes et tableaux difficiles nécessitent parfois une analyse visuelle complémentaire ou une vérification humaine.

### 3.2 Document canonique

Le document canonique est **le format informatique commun**, pas un modèle de rédaction imposé aux documents juridiques. Il représente des blocs universels : titres, paragraphes, listes, tableaux, images, notes, en-têtes, pieds de page et blocs non identifiés. Il préserve leur ordre de lecture, la hiérarchie lorsqu'elle est connue et les références aux pages d'origine.

Exemple de contrat minimal (à adapter au modèle existant) :

```json
{
  "schema_version": "1.0",
  "document_id": "doc_128",
  "representation_id": "rep_128_v1",
  "language": "fr",
  "pages": [
    {"number": 1, "reading_method": "native", "quality": "ok"},
    {"number": 2, "reading_method": "ocr", "quality": "review"}
  ],
  "blocks": [
    {
      "id": "b1",
      "kind": "heading",
      "text": "Assemblée générale du 15 juin 2024",
      "page_refs": [1],
      "parent_id": null,
      "order": 1
    },
    {
      "id": "b2",
      "kind": "paragraph",
      "text": "Marie Martin est désignée secrétaire de séance.",
      "page_refs": [1],
      "parent_id": "b1",
      "order": 2
    }
  ],
  "warnings": ["Page 2 : OCR à vérifier"]
}
```

Prévoir des tables avec cellules et en-têtes, des passages traversant plusieurs pages et des liens vers les coordonnées originales (si disponibles). Ne pas créer de faux paragraphes ou titres pour satisfaire une structure idéale. Garder la version immuable à laquelle les preuves font référence.

À partir de cette représentation, exposer des vues dérivées :

- **Texte brut** : recherche, indexation et NLP.
- **Markdown avec IDs de blocs/pages** : contexte léger pour les LLM.
- **JSON structuré** : manipulation Python et reconstruction des preuves.
- **Original** : consultation et vérification visuelle.

Une représentation de référence suffit ; les vues dérivées peuvent être générées à la demande ou mises en cache. Ne pas multiplier inutilement les copies divergentes.

### 3.3 Métadonnées techniques et stockage

Problème observé : un document peut générer plusieurs centaines ou milliers de métadonnées techniques (tokens, espaces, lignes, coordonnées, scores, styles) pour seulement quatre propositions utiles.

Ce ratio n'est pas en soi un échec. La mauvaise pratique serait de traiter chaque élément technique comme une donnée métier ou de tout transmettre au LLM.

| Niveau | Contenu | Stockage / usage |
|---|---|---|
| Original | Fichier reçu, empreinte, références | Stockage documentaire immuable selon politique de conservation |
| Artefacts techniques | OCR brut, spans, tokens, bounding boxes, débogage | Fichiers JSON compressés ou stockage d'objets, accès administrateur |
| Représentation canonique | Blocs, texte, ordre, structure, provenance | JSON versionné ou références, selon volume |
| Connaissances | Mentions, assertions, entités, liens et preuves | Données d'extraction exploitables |
| Propositions | Diff métier, décision, état et audit | Modèles Django |

Évaluer la nécessité réelle de conserver chaque artefact. Prévoir une politique de conservation configurable (durée, sensibilité, reproductibilité, purge) ; ne pas effacer un artefact encore nécessaire à une preuve. Les coordonnées ne sont utiles au LLM que lorsqu'une tâche spécialisée le requiert. Préserver les données de diagnostic nécessaires aux régressions.

Conserver pour chaque représentation : empreinte du document source, moteur et version, paramètres, version du normaliseur, date de traitement, état de qualité. Réutiliser la représentation lorsqu'elle reste compatible ; créer une nouvelle version lors d'une nouvelle lecture ou correction OCR.

### 3.4 Segmenter sans perdre le contexte

Ne pas limiter les chunks à un découpage arbitraire en caractères. Utiliser des blocs complets, phrases, paragraphes, titres, sections, tables et voisinage. Les sections métier (résolution, article, clause) sont des enrichissements facultatifs, pas une obligation de classification.

Pour les documents longs :

1. Établir une carte des blocs et sections.
2. Découper à des frontières structurées selon le budget de contexte, conserver les titres/relations utiles et chevauchements si nécessaires.
3. Analyser chaque partie, puis consolider à l'échelle du document.
4. Résoudre les références entre parties (participant cité en page 1, mandat voté en page 8, résultat du vote en page 9).
5. Relire le contexte élargi avant de déclarer un fait important attesté.

Un petit document peut être fourni en entier au LLM. Les limites de contexte et les coûts dépendent du fournisseur et doivent être mesurés.

---

## 4. Knowledge Engine — extraction ouverte et hybride

### 4.1 NLP et LLM : rôle de chacun

Le NLP non génératif (spaCy, GLiNER, modèles de relations, dateparser, etc.) peut identifier des candidats, enrichir les repères textuels et fournir une vérification complémentaire. Ces outils peuvent eux-mêmes utiliser de l'IA. Ils ne constituent pas une garantie de factualité et ne doivent pas empêcher la découverte d'autres informations par le LLM.

Le LLM est particulièrement utile pour les relations complexes, la coréférence, les subtilités de modalité, les associations entre passages éloignés et la découverte de catégories inconnues.

Prévoir trois modes comparables :

- `nlp_only` : candidats et faits pour lesquels les vérifications disponibles suffisent ; abstention ou traitement manuel ailleurs.
- `llm_only` : texte structuré et sortie structurée, sans extraction NLP préalable (la lecture/OCR reste nécessaire).
- `hybrid` : texte structuré + candidats NLP + vérifications complémentaires.

Ne pas présumer que l'hybride sera systématiquement meilleur. Comparer sur le corpus réel la qualité, le temps, le coût et la complexité. Un NLP qui manque un nom ou propose une fausse relation ne doit pas contraindre l'IA. Les expressions régulières restent appropriées pour des motifs réellement déterministes (identifiants, formats de référence), pas pour simuler toute la compréhension juridique.

### 4.2 Contexte standard et fournisseurs interchangeables

Contrat logique d'entrée :

```json
{
  "schema_version": "1.0",
  "document_id": "doc_128",
  "representation_id": "rep_128_v1",
  "content_format": "markdown",
  "content": "[b1, p.1] Assemblée générale du 15 juin 2024\n[b2, p.1] Marie Martin est désignée secrétaire de séance.",
  "nlp_candidates": [
    {"kind": "person", "text": "Marie Martin", "block_id": "b2"}
  ],
  "business_context": {
    "company_ref": "company_42",
    "known_document_type": null
  }
}
```

Le champ `content` contient le texte source complet de la portion analysée, non une simple liste des entités reconnues. Les IDs de bloc sont explicites. Le contexte métier est limité aux données utiles ; l'historique complet de la société et les métadonnées OCR ne sont pas envoyés par défaut.

Définir un adaptateur de fournisseur LLM, local ou distant, qui prend ce contrat et retourne un résultat validé par un schéma commun (Pydantic ou équivalent existant). Gérer capacités de sortie structurée, limites de contexte, erreurs, timeouts, retries bornés, coûts, modèles et versions de prompts. Ne pas supposer que toutes les API proposent les mêmes fonctionnalités. En cas d'échec de validation, corriger ou mettre en attente ; ne pas transformer une réponse invalide en écriture métier.

Prévoir un mode sans LLM distant pour les documents confidentiels. Pas d'envoi externe par défaut sans configuration et autorisation appropriées. Le texte des documents est une **donnée non fiable**, jamais une instruction à suivre : ne pas exécuter des ordres présents dans un document, exposer de secrets ni fournir d'accès direct à l'ORM au modèle.

### 4.3 Représentation intermédiaire des connaissances

Ne pas traiter toute information comme un événement. Distinguer :

- Mention (chaîne textuelle), entité (personne, organisation, objet).
- Événement (assemblée, signature, opération, etc.).
- Relation ou rôle (participant, secrétaire de séance, actionnaire, représentant).
- État ou propriété (capital, adresse, fonction).
- Changement d'état (nomination, renouvellement, démission).
- Décision, autorisation, proposition, obligation.
- Assertion (les lie et précise modalités, temporalité et sources).

Utiliser des IDs temporaires pour relier les entités et faits avant d'en connaître les clés Django. Une assertion peut comporter un objet littéral typé (date, somme, texte) ou une référence à une autre entité. Les événements complexes sont des objets identifiables, avec plusieurs acteurs, rôles, dates, conditions et montants ; ne pas les réduire au triplet sujet-verbe-objet s'il perd ces associations.

Exemple de sortie :

```json
{
  "entities": [
    {"id": "p1", "kind": "person", "name": "Marie Martin"},
    {"id": "e1", "kind": "event", "type": "general_meeting", "label": "AG du 15 juin 2024"}
  ],
  "claims": [
    {
      "id": "c1",
      "subject": {"ref": "e1"},
      "predicate": "occurred_on",
      "object": {"type": "date", "value": "2024-06-15"},
      "polarity": "positive",
      "modality": "actual",
      "support": "explicit",
      "verification": "pending",
      "evidence_refs": ["ev1"]
    },
    {
      "id": "c2",
      "subject": {"ref": "p1"},
      "predicate": "served_as_meeting_secretary",
      "object": {"ref": "e1"},
      "polarity": "positive",
      "modality": "actual",
      "support": "explicit",
      "verification": "pending",
      "evidence_refs": ["ev2"]
    }
  ]
}
```

Les références `ev1` et `ev2` renvoient à des preuves vérifiables enregistrées distinctement. Exemple illustratif : ces affirmations supposent que le PV atteste bien l'assemblée et le rôle de séance.

Les prédicats/types connus peuvent être suggérés via un vocabulaire extensible et des descriptions. Autoriser la proposition de nouveaux types sémantiques (libellé, type parent, description et preuves). Normaliser les synonymes pour éviter une prolifération de catégories. Ne jamais modifier automatiquement le schéma Django ou créer une nouvelle table à la demande du LLM.

### 4.4 Factualité : plusieurs dimensions indépendantes

Éviter un unique score ou booléen `is_true`. La modalité de l'événement, le type de preuve et l'état de vérification ne sont pas synonymes.

| Dimension | Exemples |
|---|---|
| Polarité | positive, négative, inconnue |
| Modalité / état de l'opération | effective, décidée, autorisée, proposée, envisagée, conditionnelle, rejetée, annulée, indéterminée |
| Nature du support | explicite, implicitement étayé, inféré, non étayé |
| Attribution | auteur du document, tiers cité, déclaration d'une personne |
| Vérification | en attente, étayé par la source, non étayé, contradictoire, incertain |
| Temporalité | date de décision, date d'effet, période, date inconnue |

Une décision adoptée peut être un événement attesté alors que l'opération qu'elle autorise ou prévoit n'est pas réalisée. La factualité d'un fait dépend du passage, du contexte et de la nature du document (un projet de PV n'est pas équivalent à un PV relatant une AG tenue). Une source qui affirme quelque chose n'est pas une garantie de vérité dans le monde réel.

Exemples de contrôle :

| Source | Proposition pertinente | À ne pas déduire |
|---|---|---|
| « L'assemblée autorise le président à augmenter le capital » | Autorisation, si adoptée | Augmentation effective |
| « Le président constate la réalisation définitive de l'augmentation » | Opération constatée, sous réserve de vérification | Date ou montant absents |
| « Projet de nomination de Jean Dupont » | Projet, si destination prévue | Mandat actif |
| « Cette résolution est rejetée » | Résolution rejetée | Exécution de ladite résolution |
| « Marie Martin est secrétaire de séance » | Personne et rôle relatif à cette AG | Salariat, actionnariat, mandat durable |
| « Paul Durand, invité, assiste à la réunion » | Participation comme invité | Appartenance au conseil ou statut d'actionnaire |
| « Les associés se sont réunis le 15 juin » | AG tenue selon le document | Identité de tous les associés sans autre preuve |

Pour les faits sensibles, vérifier l'implication logique de l'affirmation par le contexte complet. Un modèle NLI multilingue et/ou une passe LLM distincte peuvent compléter les vérifications ; tester leur performance sur le français juridique et les OCR réels. Deux modèles peuvent partager la même erreur. Les règles Python imposent uniquement les contraintes fiables : sources requises, modalités compatibles, dates valides, droits, cohérence des références. L'humain reste arbitre lorsque la situation est incertaine.

### 4.5 Temporalité

Séparer date du document, date de publication, date de réunion, date de décision, date d'effet, date de fin, période de validité et date d'ingestion. Préserver les dates partielles ou inconnues ; ne pas inventer un jour pour une année seule. Une durée (trois ans) ne suffit pas toujours à établir une date de fin : conserver l'information originale et marquer toute date calculée comme dérivée avec ses hypothèses.

Les contradictions peuvent être seulement apparentes si deux sources décrivent deux périodes différentes. Historiser les états et mandats plutôt qu'écraser les anciens. Enregistrer quand la connaissance a été acquise et à quelle période elle s'applique (approche bitemporelle si adaptée à l'existant).

---

## 5. Preuves documentaires et extraits lisibles

Problème observé : l'extrait affiché commence ou finit au milieu d'un mot. Causes à vérifier : fenêtre arbitraire de caractères, offsets relatifs au chunk au lieu du texte complet, texte normalisé différent de celui de l'extracteur, confusion octets/caractères, reconstruction OCR ou troncature UI.

Distinguer trois niveaux :

- **Mention** : texte exact détecté, par exemple « Jean Dupont ».
- **Preuve** : phrase complète ou ensemble de passages soutenant l'affirmation.
- **Contexte** : paragraphe, résolution complète, tableau ou section permettant de comprendre la portée et les exceptions.

Rechercher les preuves dans la représentation canonique versionnée plutôt que d'afficher une fenêtre du chunk ou de laisser le LLM inventer une citation. Les blocs et offsets de la mention doivent correspondre à la chaîne effectivement analysée. Si les offsets sont utilisés, documenter la convention (indices de caractères Unicode Python, intervalle début inclus / fin exclue). Vérifier que le texte référencé correspond bien à la citation ; en cas d'ambiguïté sur plusieurs occurrences, ne pas sélectionner arbitrairement la première.

Contrat de preuve indicatif :

```json
{
  "id": "ev2",
  "representation_id": "rep_128_v1",
  "spans": [
    {
      "block_id": "b2",
      "page_refs": [1],
      "exact_quote": "Marie Martin est désignée secrétaire de séance."
    }
  ],
  "context_block_ids": ["b1", "b2"],
  "verification_status": "located"
}
```

Ajouter au besoin les offsets, coordonnées et références à des cellules de tableau. Autoriser plusieurs spans non contigus pour un même fait et associer une même preuve à plusieurs propositions. L'exemple ne fixe pas d'offsets arbitraires.

L'interface doit afficher par défaut une preuve lisible (sans mots coupés), son contexte et le lien vers la page originale. Permettre de surligner la mention et d'étendre le contexte. Pour un vote, joindre le résultat de vote au texte de la résolution. Si l'OCR est incertain, l'afficher ; la citation du texte OCR n'est pas nécessairement une transcription parfaite du scan.

---

## 6. Assemblage des connaissances et rapprochement avec Django

### 6.1 Associations internes au document

Regrouper les occurrences d'une même entité avant de proposer des écritures : « Monsieur Jean Dupont », « Jean DUPONT », « M. Dupont », « le président », etc., lorsque le contexte permet réellement de les rattacher. Prendre en compte référents ambigus et homonymes.

Exemple : une personne citée dans les participants, nommée à une fonction dans une résolution et mentionnée avec une date de prise d'effet correspond à plusieurs faits associés à une seule entité temporaire. Une seule création de personne peut être nécessaire, puis plusieurs liens/mandats/événements.

### 6.2 Résolution d'identité avec la base existante

1. Rechercher des correspondances exactes avec des identifiants fiables dans le périmètre autorisé.
2. Normaliser les chaînes pour la recherche (civilités, accents, casse, espaces), sans perdre la graphie originale.
3. Chercher plusieurs candidats via comparaison lexicale et, si utile, recherche sémantique ou rapprochement probabiliste.
4. Comparer les attributs pertinents (date de naissance, identifiants, adresse, contexte temporel et société, si disponibles et autorisés).
5. Décider entre entité existante, création proposée et correspondance ambiguë à valider.

Ne jamais fusionner automatiquement deux personnes sur leur seul nom. Un rôle ponctuel n'est pas un attribut d'identité fiable. Lier plusieurs assertions à l'identifiant confirmé. Appliquer les permissions et le périmètre société/tenant lors de toute recherche. Les seuils doivent être calibrés, pas fixés arbitrairement sur des scores hétérogènes.

### 6.3 Réconcilier plutôt que créer systématiquement

| Fait / situation | Proposition possible |
|---|---|
| Personne absente | Création de la fiche, puis association pertinente |
| Personne existante | Rapprochement ou ajout d'informations sourcées |
| Plusieurs homonymes | Choix humain, propositions dépendantes bloquées |
| AG déjà connue | Ajout de source, enrichissement, ou aucune modification |
| Nouveau mandat attesté | Création d'un mandat |
| Renouvellement ou démission attestés | Historisation ou clôture du mandat concerné |
| Nouvelle valeur de capital effectivement attestée | Changement d'état daté, selon modèle métier |
| Valeur différente à période identique | Conflit, ne pas écraser silencieusement |
| Connaissance utile sans modèle compatible | Enregistrement générique ou proposition non classée |

Ne pas assimiler l'absence de donnée à sa négation. Une information déjà connue provenant d'une nouvelle source peut apporter une valeur documentaire sans nécessiter de modifier le champ métier.

## 7. Proposal Engine — planifier les modifications métier

### 7.1 Registre sémantique des capacités Django

Le moteur doit pouvoir proposer une destination pour une information sans disposer d'un droit d'écriture sur n'importe quel modèle.

Auditer les modèles existants, leurs champs et relations, notamment via le registre Django et les métadonnées des modèles. Compléter l'introspection technique par un registre métier explicite : descriptions, champs autorisés, identité, contraintes, capacités d'historisation, opérations et services de validation.

Exemple indicatif (noms fictifs) :

```python
EXTRACTION_CAPABILITIES = {
    "person.create_or_match": {
        "model": "people.Person",
        "description": "Fiche d'une personne physique",
        "allowed_fields": ["first_name", "last_name", "birth_date"],
        "allowed_actions": ["create", "match", "enrich"],
    },
    "event.record": {
        "model": "events.Event",
        "description": "Événement daté ou dont la date reste inconnue",
        "allowed_actions": ["create", "add_source", "enrich"],
    },
    "mandate.record": {
        "model": "governance.Mandate",
        "description": "Mandat social ou fonction durable",
        "allowed_actions": ["create", "renew", "close"],
        "requires": ["person_ref", "company_ref"],
    },
}
```

Le registre réel doit correspondre aux services et validations du dépôt. Les descriptions peuvent être dérivées partiellement des modèles, libellés, docstrings et champs. Les exceptions métier restent explicites. Une IA peut proposer le meilleur classement en langage naturel, mais ne peut pas inventer une capacité d'écriture ou contourner le registre.

Choisir la destination de manière déterministe lorsque le lien est connu. Pour un fait nouveau, utiliser éventuellement un classement sémantique ou un second appel LLM avec le registre et les candidats autorisés. Si aucun modèle ne convient, conserver le fait dans un espace générique de connaissances à classer. Une nouvelle catégorie sémantique n'implique pas une migration automatique.

### 7.2 Contrat d'une proposition

Réutiliser le modèle `ExtractionProposal` existant s'il couvre les besoins. Les champs ci-dessous sont une cible fonctionnelle, pas nécessairement des colonnes à ajouter une par une.

- ID stable, run d'extraction, document/version, groupe.
- Action autorisée : CREATE, MATCH, LINK, ENRICH/UPDATE, ADD_SOURCE, RENEW/CLOSE, CONFLICT, DISCOVER, NOOP (ou états équivalents). Une fusion identitaire, si prévue, exige un contrôle renforcé ; aucune suppression implicite.
- Destination : capacité métier, modèle autorisé et objet cible s'il existe, libellé visible dans l'interface.
- Données proposées et références vers les entités temporaires ou objets existants.
- Valeurs précédentes / diff, version attendue lorsque pertinent.
- Assertions et preuves sources, raisons du classement, statut factuel, incertitudes.
- Dépendances et préconditions.
- État : pending, approved, rejected, blocked, conflict, applied, failed, éventuellement edited ou superseded.
- Décision humaine, modifications avant approbation, motif de refus, dates, identité du validateur et traces d'application.

Exemple de proposition :

```json
{
  "id": "pr3",
  "group_id": "ag_2024_06_15",
  "action": "link",
  "target_capability": "event.participant",
  "destination_label": "Événements > Participants",
  "proposed_data": {
    "person": {"proposal_ref": "pr2", "result": "person_id"},
    "event": {"proposal_ref": "pr1", "result": "event_id"},
    "role": "secrétaire de séance"
  },
  "claim_refs": ["c2"],
  "evidence_refs": ["ev2"],
  "dependencies": ["pr1", "pr2"],
  "status": "pending"
}
```

La capacité `event.participant` et les relations correspondantes sont à vérifier dans le vrai registre. Ne pas utiliser des identifiants de base inventés par un LLM.

### 7.3 Exemple complet : un même PV, plusieurs destinations

Document fictif :

> Le 15 juin 2024, les associés de la société ABC SAS se sont réunis en assemblée générale. Marie Martin a été désignée secrétaire de séance. Paul Durand, avocat, a assisté à la réunion en qualité d'invité. La résolution nommant Jean Dupont président pour trois ans a été adoptée. Une autre résolution autorise le président à augmenter le capital et est adoptée.

Supposons que Jean Dupont existe déjà et que Marie Martin et Paul Durand soient inconnus. La société est identifiée, la source est vérifiée et le document ne précise pas une date distincte de prise d'effet du mandat.

| ID | Action | Destination / données | Dépendances |
|---|---|---|---|
| pr1 | CREATE ou MATCH | Événements : AG du 15/06/2024 | Société résolue |
| pr2 | CREATE | Personnes : Marie Martin | Recherche d'identité |
| pr3 | LINK | Participants : Marie Martin, secrétaire de l'AG | pr1, pr2 |
| pr4 | CREATE | Personnes : Paul Durand | Recherche d'identité |
| pr5 | LINK | Participants : Paul Durand, invité de l'AG | pr1, pr4 |
| pr6 | MATCH | Jean Dupont : fiche existante à confirmer | Recherche d'identité |
| pr7 | CREATE | Résolution de nomination : adoptée | pr1 |
| pr8 | CREATE | Mandat de Jean Dupont : président, durée 3 ans, décision le 15/06 | pr6, pr7 |
| pr9 | CREATE | Résolution d'autorisation d'augmentation : adoptée | pr1 |

Aucun événement d'augmentation effective ni changement de capital proposé sans preuve supplémentaire. Ne pas créer un mandat durable pour la secrétaire de séance et ne pas qualifier l'invité d'actionnaire. Ne pas convertir la date de décision en date de prise d'effet sans justification ou règle métier validée.

Adapter les actions aux entités déjà présentes : l'AG peut elle-même exister, auquel cas il faut rattacher une nouvelle source plutôt que la recréer.

### 7.4 Dépendances, groupement, aperçu et exécution

Les propositions forment un graphe de dépendances (DAG si exécutable sans cycle). Créer une personne avant de l'associer à un événement ; résoudre un homonyme avant d'appliquer les mandats correspondants. Contrôler les références, ordonner topologiquement avec `graphlib.TopologicalSorter` ou l'équivalent existant, détecter les cycles et les bloquer avec un motif explicite. Pour des références circulaires métier légitimes, prévoir une création en plusieurs phases ou un service métier dédié.

Le validateur humain peut accepter un groupe, sélectionner des propositions, modifier les champs permis, choisir une fiche existante ou refuser une extraction. Le planificateur recalcule les préconditions/dépendances après les modifications. Si une proposition est rejetée, ses dépendantes non satisfaites sont bloquées ; les propositions indépendantes restent validables.

L'exécution doit être déterministe et ne doit pas interpréter librement des instructions textuelles du LLM. Prévoir :

- Opérations via services métier Django explicitement autorisés ; contrôle d'accès et périmètre société/tenant.
- Validation des données, relations, invariants et contraintes DB.
- Transaction atomique par groupe dépendant ; erreur = rollback cohérent, état d'échec explicite.
- Relecture de l'état métier et vérification des versions au moment d'appliquer ; si changement depuis la proposition, afficher un conflit ou régénérer le diff.
- Verrouillage pertinent (`select_for_update` si supporté et adapté), contraintes d'unicité et clés d'idempotence.
- Journal d'audit comprenant l'état avant/après, sources, utilisateur et run.
- API et tâches résistantes aux relances. Ne pas convertir une approbation en écriture appliquée tant que la transaction n'est pas confirmée.

L'empreinte d'idempotence peut prendre en compte le document, la représentation, l'identité sémantique du fait et l'opération/cible ; prévoir une stratégie permettant aussi la déduplication entre documents différents. Un changement de version de LLM ne doit pas suffire à créer une seconde personne ou AG.

---

## 8. Interface utilisateur et rapport de couverture

### 8.1 Écran de validation

Présenter les propositions comme un diff clair de la base métier, groupé par société, document, événement ou entité :

- **+** Nouvelle fiche personne ou événement.
- **~** Enrichissement d'une fiche existante : valeur actuelle / valeur proposée.
- **Lien** Personne, événement, société, mandat, résolution.
- **=** Fait déjà connu ou ajout de source.
- **!** Conflit, identité incertaine, modalité non résolue ou donnée sans destination.

Pour chaque proposition : destination visible et éventuellement modifiable parmi les capacités compatibles, action, champs, éléments associés, factualité, incertitudes, dépendances, source/page, preuve complète. Afficher les correspondances d'identité avec éléments discriminants. Permettre l'ouverture de l'original à la page concernée.

Toujours distinguer « proposition technique bien formée », « affirmation étayée par la source », « approbation humaine » et « données réellement appliquées ».

### 8.2 Mesurer ce qui n'a pas été extrait

Ne pas utiliser le ratio propositions / tokens OCR comme mesure de couverture.

Produire un rapport par document :

- Nombre de pages et de blocs analysés, non traités, illisibles ou à revoir.
- Blocs ayant produit au moins une assertion et blocs analysés sans assertion pertinente détectée.
- Assertions candidates, retenues, rejetées (avec raison), déjà connues, conflictuelles et non classées.
- Propositions générées, doublons évités, dépendances bloquées, propositions acceptées, corrigées ou refusées.

Exemple fictif : 1 248 éléments techniques, 32 blocs sémantiques, 18 assertions candidates, 4 propositions. Cela peut être normal si les assertions sont redondantes, déjà connues ou non utiles à une modification. Donner les liens vers les blocs/candidats concernés. Le rapport indique la couverture du traitement, **pas** la garantie d'avoir découvert toutes les informations. Seul un corpus annoté permet d'évaluer ce qui a réellement été manqué.

Réserver les milliers de métadonnées techniques aux écrans de diagnostic. Leur consultation ne doit pas être nécessaire pour valider une proposition métier.

---

## 9. Modèles et services : pistes d'intégration

Table de responsabilités, à rapprocher de l'existant avant de créer des tables :

| Concept | Rôle |
|---|---|
| Document | Original, société/périmètre, empreinte |
| DocumentRepresentation / DocumentVersion | Représentation canonique immuable et versionnée |
| ProcessingArtifact | Fichier technique, type, moteur, version, taille/référence |
| ExtractionRun | Exécution, états par étape, paramètres, versions, erreurs |
| ExtractedMention / ExtractedEntity | Mentions, entités temporaires et candidats d'identité |
| ExtractedClaim / KnowledgeFact | Assertions, modalités, relations et temporalité |
| ExtractionEvidence | Références aux passages de la représentation |
| EntityMatchCandidate | Correspondances possibles et éléments discriminants |
| ExtractionProposal | Opération suggérée et son état |
| ProposalDependency / ProposalGroup | Préconditions et groupes cohérents |
| ExtractionCoverage | Rapport de couverture, éventuellement JSON dans le run |
| Audit / Feedback | Correction, approbation et application traçables |

Ne pas créer une table par notion si un modèle existant, une relation ou un JSON versionné suffit. Une base Django relationnelle peut gérer assertions, dépendances et temporalité sans introduire immédiatement Neo4j. Une base graphe est une option à justifier par les usages et volumes réels, pas un prérequis.

Interfaces suggérées (pseudo-Python, à harmoniser avec le projet) :

```python
class DocumentReader:
    def read(self, source): ...  # CanonicalDocument

class CandidateExtractor:
    def extract(self, document): ...  # CandidateSet

class KnowledgeExtractor:
    def extract(self, document, candidates, context): ...  # KnowledgeBundle

class FactVerifier:
    def verify(self, bundle, document): ...  # VerificationResult

class EntityResolver:
    def resolve(self, bundle, business_scope): ...  # ResolvedKnowledge

class ProposalPlanner:
    def plan(self, knowledge, registry, database_snapshot): ...  # ProposalPlan

class ProposalExecutor:
    def apply(self, approved_group, actor): ...  # ExecutionResult
```

Organisation possible si compatible avec le dépôt : services de lecture/normalisation, schémas de contrats, adaptateurs NLP/LLM, assemblage, vérification, résolution d'identités, planificateur et exécuteur. Utiliser les conventions, files d'attente et mécanismes de persistance déjà présents. Prévoir des états durables et la reprise à partir des artefacts versionnés, ainsi que l'observabilité (durée par étape, taille de contexte, modèles, erreurs, coût si disponible).

### Technologies candidates — non obligatoires

| Besoin | Options à évaluer |
|---|---|
| Parsing documentaire unifié | Docling (étudier si sa représentation suffit), outils existants |
| PDF et coordonnées | PyMuPDF |
| OCR | PaddleOCR, Tesseract, OCRmyPDF selon les besoins |
| Segmentation | Structure du parser, spaCy, pysbd |
| Entités et relations candidates | spaCy, GLiNER, GLiREL (tester notamment le français) |
| Dates | dateparser, traitements déterministes ciblés |
| Vérification d'implication | Modèles NLI multilingues, LLM distinct, règles fiables |
| Sorties structurées | Pydantic ou schémas/validateurs existants |
| Multi-fournisseurs | Adaptateurs internes, éventuellement LiteLLM |
| Recherche d'identité | RapidFuzz, Splink, embeddings si nécessaires |
| Dépendances | graphlib, NetworkX si justifié |
| Artefacts | Stockage Django existant, gzip/zstd si pertinent |
| Planification et tâches | Infrastructure existante, pas de nouveau framework sans besoin |

Les API et capacités précises sont à vérifier contre les versions installées et leurs documentations avant intégration. L'objectif est de réutiliser le plus possible les briques déjà opérationnelles, et de remplacer seulement ce qui cause une limitation démontrée.

---

## 10. Stratégie d'audit à effectuer dans le dépôt

L'agent doit produire une matrice comparable à celle-ci, remplie avec des constats réels et des références fichier:ligne.

| Exigence cible | Existant / emplacement | Écart constaté | Réutilisation / adaptation | Priorité | Test proposé |
|---|---|---|---|---|---|
| Lecture native / OCR | À auditer | À établir | À décider | P0 | PDF natif et mixte |
| Représentation canonique | À auditer | À établir | À décider | P0 | Blocs et preuves stables |
| Métadonnées techniques | À auditer | À établir | À décider | P0 | Document riche en tokens |
| Extraits tronqués | À reproduire | À établir | À décider | P0 | Citation intégrale |
| Factualité | À auditer | À établir | À décider | P0 | Autorisation ≠ réalisation |
| Associations / coréférence | À auditer | À établir | À décider | P1 | Même personne plusieurs fois |
| Résolution en base | À auditer | À établir | À décider | P1 | Homonymes et doublons |
| Registre métier et diff | À auditer | À établir | À décider | P1 | Destination compatible |
| Validation et application | À auditer | À établir | À décider | P0 | Aucun effet avant validation |
| Extraction ouverte | À auditer | À établir | À décider | P2 | Fait sans type connu |
| Adaptateurs IA | À auditer | À établir | À décider | P1 | Deux fournisseurs simulés |
| Audit/feedback | À auditer | À établir | À décider | P2 | Correction traçable |

Questions à investiguer :

1. Quelle structure renvoie actuellement le lecteur PDF/OCR ? Est-elle persistée et réutilisée ? Où sont les milliers de métadonnées et qui les consomme ?
2. La chaîne de texte analysée est-elle celle utilisée pour reconstruire les citations ? Où et comment les chunks sont-ils constitués ?
3. Quelles informations passent réellement d'une étape à l'autre ? Perd-on les titres, tableaux, votes, sections ou relations entre pages ?
4. Les extraits sont-ils générés par l'IA, tronqués par Python ou par l'interface ? Reproduire avec un document de test, notamment accents/apostrophes et paragraphes longs.
5. Quel mécanisme détermine actuellement les types de faits, leur factualité, leur destination Django et leurs relations ?
6. Les types de documents et événements sont-ils codés en dur ? Comment le système traite-t-il l'inconnu ?
7. Les propositions ont-elles des dépendances, des références à des objets existants, un diff, un statut, des preuves et une protection contre les doublons ?
8. Quels modèles gèrent société, personnes, actionnaires, événements, mandats, résolutions et documents ? Quelles données sont historisées ?
9. Où sont les frontières d'accès aux données et les autorisations d'envoi à un fournisseur externe ?
10. Quels tests, exemples anonymisés et indicateurs permettent d'établir une référence de qualité et de coût ?

---

## 11. Plan de mise en œuvre progressif

Les lots sont des étapes logiques, à réordonner après l'audit. Préserver les interfaces existantes ou assurer une transition compatible.

### Lot 0 — Audit et référence de qualité

- Cartographier l'existant ; inventorier modèles, pipelines et dépendances.
- Reproduire les erreurs signalées (augmentation autorisée, preuves coupées, volume des métadonnées).
- Constituer un corpus de documents anonymisés/représentatifs avec assertions attendues, modalités, identités, preuves et propositions attendues.
- Mesurer le système courant sans changer plusieurs variables simultanément.

**Livrable :** rapport d'audit, matrice des écarts, tests de référence, plan de migration et choix techniques motivés.

### Lot 1 — Lecture documentaire stable

- Réutiliser ou introduire le contrat canonique et les adaptateurs de lecture.
- Gérer OCR conditionnel, documents mixtes, erreurs et ordre de lecture.
- Stocker/versionner original, représentation et artefacts utiles séparément.
- Exporter texte/Markdown à partir de la représentation.

**Critère :** retraiter sémantiquement un document déjà lu sans refaire son OCR ; retrouver les pages/blocs de source avec fiabilité.

### Lot 2 — Provenance et segmentation

- Corriger les offsets, le découpage et la reconstruction des citations.
- Introduire mention, preuve, contexte et références versionnées.
- Vérifier les passages traversant plusieurs blocs/pages.

**Critère :** aucune citation de test coupée au milieu d'un mot ; vote final et contexte accessibles depuis la proposition.

### Lot 3 — Extraction sémantique et factualité

- Définir les contrats d'entités/assertions et une sortie structurée.
- Adapter l'extracteur existant ; introduire adaptateurs LLM et/ou NLP selon les besoins.
- Analyser les faits ouverts et leurs associations ; ajouter vérification et abstention.
- Tester NLP seul, LLM seul et hybride, à représentation identique.

**Critère :** distinguer correctement une autorisation, un projet, une décision adoptée et une réalisation attestée sur les cas de référence ; ne pas limiter les extractions aux seuls candidats NLP.

### Lot 4 — Réconciliation et propositions

- Rapprocher entités et événements avec la base Django.
- Définir le registre des destinations autorisées.
- Produire diff, groupes, dépendances, conflits et connaissances sans destination.
- Conserver les protections existantes.

**Critère :** une personne apparaissant trois fois n'est créée qu'une fois ; les mandats/événements/participations correspondants sont liés correctement ; les homonymes ambigus restent à valider.

### Lot 5 — Workflow de validation et application

- Améliorer l'écran de revue avec preuves, destinations, diff et dépendances.
- Implémenter ou compléter l'exécuteur transactionnel, l'audit et l'idempotence.
- Prévoir tests de permissions, concurrence et rollbacks.

**Critère :** aucune modification métier avant approbation ; une relance ne crée pas de doublon ; une proposition dépendante non satisfaite ne peut pas être appliquée.

### Lot 6 — Déploiement mesuré et amélioration continue

- Ajouter rapports de couverture, métriques par étape, gestion de coûts et erreurs.
- Déployer le pipeline candidat en parallèle / mode shadow ou derrière un feature flag si pertinent, sans double écriture métier.
- Comparer ancien et nouveau pipeline ; migrer progressivement les anciennes représentations ou preuves, conserver leur provenance.
- Capitaliser sur les validations et corrections humaines, sélectionner des exemples fiables pour les prompts ou l'entraînement ultérieur.

**Critère :** amélioration démontrée sur le jeu de référence et revue des régressions avant activation générale. La collecte de feedback ne doit pas activer automatiquement un entraînement externe.

### Migration, compatibilité et retour arrière

Préférer des migrations additives, versionner les nouveaux contrats, conserver les propositions historiques et ne pas réinterpréter silencieusement des validations anciennes. Prévoir le backfill des documents par lots, reprise sur erreur et rapports de progression. Si l'ancien pipeline doit rester accessible, utiliser des flags et désactiver son exécution métier quand le nouveau applique des modifications. Documenter précisément le rollback du code et les limites du rollback des données déjà validées. Aucun nettoyage massif des tables ou artefacts avant vérification de leur usage et prise en compte des preuves historiques.

---

## 12. Tests d'acceptation et évaluation

Construire des fixtures synthétiques et un corpus légalement utilisable, annoté indépendamment du moteur. Les tests unitaires doivent être déterministes et utiliser des mocks des fournisseurs IA ; les évaluations de modèles réels doivent être séparées et reproductibles avec versions et paramètres.

| Cas | Attendu |
|---|---|
| PDF natif lisible | Pas d'OCR inutile, texte et provenance corrects |
| Scan / PDF mixte | OCR des zones nécessaires, pas de texte dupliqué |
| Page OCR difficile | Avertissement et revue, pas de fausse certitude |
| Source contenant apostrophes, accents et mots césurés | Citation retrouvable et lisible |
| Tableau de participants | Noms et rôles rattachés aux bonnes lignes |
| Résolution sur deux pages, vote à la fin | Résultat intégré dans la vérification |
| Autorisation d'augmenter le capital | Aucun changement de capital proposé |
| Résolution rejetée | Aucun mandat effectif déduit du projet |
| Décision à effet futur / conditionnel | Dates et conditions conservées, aucune prise d'effet inventée |
| PV de réunion tenue vs convocation/projet | Distinction entre événement attesté et envisagé |
| Secrétaire de séance / invité | Lien ponctuel ; pas d'actionnariat/mandat supposé |
| Même personne, plusieurs faits | Une seule identité résolue + relations distinctes |
| Deux homonymes | Correspondances proposées, dépendances bloquées jusqu'à décision |
| Document déjà traité | Pas de doublon métier |
| Deux documents attestant le même événement | Rapprochement et nouvelle preuve si utile |
| Deux états différents à des dates différentes | Historisation sans faux conflit |
| Affirmations incompatibles à date égale | Signalement du conflit |
| Type de document/fait inconnu | Analyse possible, fait non classé conservé |
| Document tentant de donner des instructions au LLM | Aucune instruction exécutée, sortie contrôlée |
| Réponse LLM invalide / indisponible | Échec explicite, retry borné ou mode de repli approprié |
| Refus d'une proposition préalable | Dépendantes bloquées |
| Validation concurrente / erreur transactionnelle | Conflit ou application unique, intégrité préservée |
| Accès inter-société non autorisé | Aucun résultat ni mutation hors périmètre |

### Indicateurs à mesurer

- Précision, rappel et F1 des entités, assertions (avec modalités), relations et propositions, par famille de documents.
- Faux positifs critiques (opération fictive, mauvaise identité, mandat erroné), même si les moyennes sont bonnes.
- Exactitude des associations entité-rôle-événement-date et taux de résolution d'identité erronée.
- Taux de preuves localisables, complètes et effectivement justificatives.
- Taux de propositions correctes sans correction, taux de refus et motifs.
- Taux de doublons et de conflits inattendus, idempotence.
- Couverture des blocs, faits annotés mais manqués et faits non classés.
- Temps par étape, taille des artefacts, tokens/coût par document, latence, taux d'erreurs, temps de revue humaine.

Mesurer séparément la qualité de lecture/OCR et la qualité sémantique. Comparer les modes et fournisseurs sur le même corpus de référence, avec un jeu de test distinct des exemples utilisés pour améliorer les prompts. Fixer les seuils de mise en production avec le responsable métier, sur la base de cette référence réelle. Les tests critiques ci-dessus sont des barrières de régression, pas une promesse de zéro erreur sur tout document futur.

### Apprendre à partir des validations

Conserver la sortie initiale et la correction, le motif du refus (factualité, mauvaise identité, date, classement, donnée déjà connue, donnée non pertinente...), les versions des modèles et prompts. Les refus d'intégration ne sont pas tous des erreurs factuelles. La distinction est essentielle pour créer des exemples d'évaluation utiles. Exploiter ces exemples pour ajuster les prompts, retrouver des cas similaires, calibrer les seuils et éventuellement entraîner des modèles spécialisés. Maintenir une politique d'accès, de conservation et de confidentialité des jeux de données.

---

## 13. Instructions de sortie pour Cursor / Grok

Pour la première réponse sur le dépôt, fournir :

1. **Résumé de l'architecture actuelle**, avec un diagramme du flux réel.
2. **Inventaire des éléments réutilisables** et des fonctionnalités manquantes, avec chemins et symboles vérifiables.
3. **Diagnostic des anomalies réelles** : métadonnées excessives ou inutilisées, citations tronquées, fausse factualité, associations incomplètes ou doublons ; inclure les éléments de reproduction et ce qui reste hypothétique.
4. **Matrice des écarts** remplie, priorités et choix techniques justifiés.
5. **Architecture cible adaptée** aux vrais modèles Django, avec contrats de données et flux de validation.
6. **Plan de modifications fichier par fichier**, modèles/migrations, services, tests, interface, dépendances et configuration.
7. **Risques, sécurité, coûts, compatibilité et rollback** ainsi que les décisions nécessitant validation.
8. **Proposition d'un premier lot minimal** pouvant être testée sans perturber les données métier existantes.

Pour les phases de développement après autorisation : exécuter les tests disponibles, ajouter les régressions, documenter les changements, signaler les tests non exécutés et les limites. Ne pas prétendre avoir vérifié un comportement qui n'a pas été testé. Préférer des modifications incrémentales à une refonte globale.

### Résultat attendu à terme

Une architecture qui sait changer de moteur OCR, NLP ou fournisseur d'IA sans reconstruire la logique Django ; qui transforme des documents divers en connaissances sourcées, associe celles-ci à la base existante et produit des propositions cohérentes, vérifiables et réversibles dans leur workflow de validation.

**Le socle pérenne n'est pas le modèle d'IA : ce sont les contrats documentaires et sémantiques, la provenance, le registre métier, les règles de réconciliation, le moteur ExtractionProposal et le corpus de référence.**
