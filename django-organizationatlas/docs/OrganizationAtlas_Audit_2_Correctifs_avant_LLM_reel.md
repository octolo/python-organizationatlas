# OrganizationAtlas — Second audit et correctifs avant les tests LLM réels

**Mission de développement à transmettre à Grok / Cursor.**

## 0. Périmètre et instructions

- Dépôt cible : [octolo/python-organizationatlas](https://github.com/octolo/python-organizationatlas).
- Commit audité : [76b2ee389e7a0b867119a197f472d52db9651387](https://github.com/octolo/python-organizationatlas/commit/76b2ee389e7a0b867119a197f472d52db9651387), 24/12/2026.
- Commit précédent : [fa51bb03611b80a7660b28bb9e5ec43479e63ac7](https://github.com/octolo/python-organizationatlas/commit/fa51bb03611b80a7660b28bb9e5ec43479e63ac7).
- Dépendance étudiée : [octolo/python-aiproviders](https://github.com/octolo/python-aiproviders), au commit [f3824c0d634bed9befab7bd124d0d3b8989595ee](https://github.com/octolo/python-aiproviders/commit/f3824c0d634bed9befab7bd124d0d3b8989595ee).
- Documents de référence existants dans `django-organizationatlas/docs/` : `Plan_integration_extraction_documentaire_Django.md` et `Audit_implementation_OrganizationAtlas_et_plan_correctif.md`.

Ce document est un **complément ciblé** au premier audit. Il s'appuie sur le code du commit indiqué, les résultats GitHub Actions et des essais isolés des fonctions Python de fusion IA et de planification avec des réponses simulées. Aucun LLM réel n'a été appelé. Les essais ne font pas tourner Django avec sa base complète et n'ont créé aucune donnée métier ; ils démontrent le comportement des fonctions exécutées, pas la réalisation d'une transaction en production.

**Contexte important : python-aiproviders est en évolution parallèle. Ne pas attendre sa stabilisation pour corriger les défauts propres à OrganizationAtlas.** Ne pas remplacer aiproviders par une autre bibliothèque, ne pas introduire des appels directs aux SDK des fournisseurs dans OrganizationAtlas et ne pas solliciter de vraie API payante pendant les tests automatisés.

### Mission à exécuter

1. Vérifier la révision actuelle et comparer chaque constat avec le code réellement disponible. Si un correctif est déjà présent, citer son commit et le test qui le démontre.
2. Transformer les anomalies reproduites ci-dessous en tests de régression qui échouent sur la version auditée. Ajouter ensuite les correctifs de manière incrémentale.
3. Préserver les améliorations du premier audit, la compatibilité des deux packages Python/Django, les données existantes et la validation humaine.
4. Mettre la représentation intermédiaire des assertions au centre du pipeline métier. Ne pas simplement ajouter une nouvelle couche qui coexiste sans être consommée avec l'ancien planificateur.
5. Formaliser le contrat avec aiproviders et tester les vraies classes de la bibliothèque avec transport simulé, sans LLM réel.
6. Fournir une CI verte et un compte rendu précis des tests, y compris les tests ignorés et la justification. Aucune affirmation de qualité du LLM réel sans mesure.
7. Avant une migration structurante (identités, preuves persistantes), présenter l'impact, les choix et le plan de compatibilité. Ne jamais effacer les propositions appliquées/rejetées ou changer les données de production automatiquement.

Les exemples juridiques de ce document sont fictifs et servent à tester l'extraction. Il ne s'agit pas de règles juridiques exhaustives.

---

## 1. État de départ : préserver les progrès

La comparaison Git a identifié 37 fichiers modifiés ou ajoutés entre les deux commits. Les améliorations sont substantielles.

| Domaine | État au second audit |
|---|---|
| Lecture multiformat, OCR, représentation canonique | En place, améliorés |
| Version de représentation, mode demandé/réel | Améliorés ; historique à compléter |
| NLP seul, LLM seul, hybride | En place |
| Découverte des fournisseurs via aiproviders | Cohérente avec l'interface actuelle |
| Assertions génériques et preuves (`assertions.py`) | Ajoutées, mais pas encore le contrat métier unique |
| Contradictions d'événements NLP/LLM | Réconciliation partielle |
| Factualité des opérations | Défauts critiques reproduits |
| Dépendances et transactions par groupe | Améliorées, transactions de groupes implémentées |
| Identité et choix manuel | Améliorés, identité neutre et propagation à revoir |
| Historique des propositions | Appliquées/rejetées mieux protégées, supersession à compléter |
| Mode shadow | En place, comparaison des résultats |
| CI | Verte, profil NLP/OCR complet ajouté |

### Résultats GitHub Actions observés

[Run 51583319219](https://github.com/octolo/python-organizationatlas/actions/runs/51583319219) :

- [Python minimal 3.12](https://github.com/octolo/python-organizationatlas/actions/runs/51583319219/job/159430492113) : 209 réussis, 8 ignorés.
- [Python complet 3.12](https://github.com/octolo/python-organizationatlas/actions/runs/51583319219/job/159430492167) : 216 réussis, 1 ignoré (textutil nécessaire à un DOC historique).
- [Django 5.2 / Python 3.12](https://github.com/octolo/python-organizationatlas/actions/runs/51583319219/job/159430492107) : 372 réussis, 2 ignorés, 21 avertissements.
- Les autres jobs (Python 3.11, Django 3.11, lint, sécurité, maintenabilité, build et installation des wheels) ont abouti.

La CI est verte, mais elle ne couvre pas tous les scénarios adverses qui suivent. Dans le profil minimal, le test de corpus exigeant spaCy est maintenant ignoré lorsque la dépendance est absente ; le profil complet l'exécute. Ne pas masquer de nouveaux échecs par des skips ou des seuils abaissés.

---

## 2. P0 — Anomalies reproduites : moteur IA et propositions

### Méthode de reproduction

Les essais ont exécuté les fonctions du commit étudié dans un environnement isolé, sans appels externes ni ORM, à partir de pages fictives et d'un résultat initial vide. Ils ont notamment utilisé :

- `organizationatlas.extraction.ai._merge_extracted(result, extracted, pages)`
- `django_organizationatlas.services.proposals._proposal_rows(merged, event_date="", include_events=True, document=...)`

Dans les tests à intégrer au dépôt, privilégier les points d'entrée publics `extract_text(..., mode="llm_only")`, `enhance_extraction(...)` avec faux provider, puis `propose_from_extraction(...)` sur la base de test Django. Reproduire aussi en mode hybride, avec des candidats NLP corrects, incorrects et absents. Utiliser les fonctions internes pour les unit tests ciblés.

Les structures ci-dessous correspondent aux payloads simulés. Le texte de la source est fourni intégralement, et `source_text` correspond au texte de la page.

### F01 — Mandat de modalité inconnue

Source : « Jean Dupont pourrait être nommé président. »

```json
{
  "claims": [
    {
      "subject": "Jean Dupont",
      "predicate": "appointed_as",
      "object": "président",
      "modality": "unknown",
      "source_text": "Jean Dupont pourrait être nommé président.",
      "page": 1
    }
  ]
}
```

- **Observé :** `add_person` et `add_officer` pour Jean Dupont président.
- **Attendu :** conserver la mention et le projet/hypothèse ; éventuellement proposer une identité neutre, jamais un mandat effectif.

### F02 — Nomination rejetée via la liste officers

Source : « La nomination de Jean Dupont comme président est rejetée. »

```json
{
  "officers": [
    {
      "name": "Jean Dupont",
      "role": "président",
      "mandate": "appointed",
      "source_text": "La nomination de Jean Dupont comme président est rejetée.",
      "page": 1
    }
  ]
}
```

- **Observé :** `add_person` et `add_officer` avec mandat appointed.
- **Attendu :** conserver le rejet de la résolution ; aucune nomination effective. Le type appointed ne constitue pas une preuve d'adoption.

### F03 — Autorisation interprétée comme réalisation par le LLM

Source : « L'assemblée autorise le président à augmenter le capital. »

```json
{
  "entities": [
    {
      "kind": "event",
      "name": "augmentation de capital",
      "modality": "actual",
      "source_text": "L'assemblée autorise le président à augmenter le capital.",
      "page": 1
    }
  ]
}
```

- **Observé :** `add_event` : augmentation de capital, modality actual.
- **Attendu :** conserver une autorisation (l'adoption doit elle-même être étayée), jamais une augmentation effective sur cette seule preuve. Le fait que la citation existe et que le modèle déclare actual ne suffit pas.

### F04 — Actionnariat nié dans la source

Source : « Jean Dupont ne détient pas 25 % du capital. »

```json
{
  "stakeholders": [
    {
      "name": "Jean Dupont",
      "percentage": "25",
      "source_text": "Jean Dupont ne détient pas 25 % du capital.",
      "page": 1
    }
  ]
}
```

- **Observé :** `add_person` et `add_stakeholder` à 25 %.
- **Attendu :** aucune détention positive. Préserver la négation, sans déduire qu'il détient nécessairement 0 %.

### F05 — Confusion capital et droits de vote

Source : « Jean Dupont détient 25 % du capital et 40 % des droits de vote. »

```json
{
  "stakeholders": [
    {
      "name": "Jean Dupont",
      "percentage": "25",
      "basis": "capital",
      "source_text": "Jean Dupont détient 25 % du capital et 40 % des droits de vote.",
      "page": 1
    },
    {
      "name": "Jean Dupont",
      "percentage": "40",
      "basis": "voting_rights",
      "source_text": "Jean Dupont détient 25 % du capital et 40 % des droits de vote.",
      "page": 1
    }
  ]
}
```

- **Observé :** deux `add_stakeholder`, l'un à 25 %, l'autre à 40 %, sans conservation de la base de calcul dans les payloads métier.
- **Attendu :** deux propriétés différentes et sourcées, même personne, même société, bases distinctes. Si la destination actuelle ne peut pas représenter les droits de vote, les conserver comme assertion non classée, sans les confondre avec le capital.

### F06 — Factualité NLP sur les assemblées générales

Essais directs sur `event_modality(sentence, "assemblée générale")` :

| Texte | Résultat observé | Attendu |
|---|---|---|
| Assemblée générale. | actual | unknown sans autre preuve |
| L'assemblée générale pourrait se réunir en juin. | actual | proposed/conditional/unknown, jamais actual |
| L'assemblée générale n'a pas eu lieu. | actual | négation ou statut non réalisé |

Source : [engine.py, lignes 400–428](https://github.com/octolo/python-organizationatlas/blob/76b2ee389e7a0b867119a197f472d52db9651387/python-organizationatlas/src/organizationatlas/extraction/engine.py#L400-L428). Le nouveau défaut unknown est bien une amélioration, mais `_MEETING_EVENTS` et certains motifs globaux constituent encore des exceptions trop larges. Un titre, un type de document ou une mention ne suffit pas à démontrer sa tenue. Un PV relatant effectivement la réunion peut constituer une preuve documentaire, distincte d'un projet, d'une convocation ou d'une simple référence.

Ne pas corriger chacun de ces exemples par un motif lexical spécifique. Corriger la logique générale : la preuve positive doit précéder la promotion en actual, avec possibilité d'abstention et de revue.

---

## 3. P0/P1 — Faire des assertions la source unique des propositions

### 3.1 Diagnostic exact du problème

- [assertions.py, lignes 33–102](https://github.com/octolo/python-organizationatlas/blob/76b2ee389e7a0b867119a197f472d52db9651387/python-organizationatlas/src/organizationatlas/extraction/assertions.py#L33-L102) : des claims et evidence sont attachés à un résultat historique ; certains claims NLP sont déclarés supported_by_source alors que la localisation ou le support logique n'a pas été démontré.
- [ai.py, lignes 650–684](https://github.com/octolo/python-organizationatlas/blob/76b2ee389e7a0b867119a197f472d52db9651387/python-organizationatlas/src/organizationatlas/extraction/ai.py#L650-L684) : fusion des faits historiques, relations, officers et claims, qui peuvent continuer à diverger.
- [ai.py, lignes 752–806](https://github.com/octolo/python-organizationatlas/blob/76b2ee389e7a0b867119a197f472d52db9651387/python-organizationatlas/src/organizationatlas/extraction/ai.py#L752-L806) : `_merge_claim()` accepte certains mandats unknown/planned ; le pont vers holds_role ne propage pas une modalité suffisamment contrôlée.
- [ai.py, lignes 809–875](https://github.com/octolo/python-organizationatlas/blob/76b2ee389e7a0b867119a197f472d52db9651387/python-organizationatlas/src/organizationatlas/extraction/ai.py#L809-L875) : `_merge_officer()` et `_merge_stakeholder()` ouvrent des chemins parallèles, sans garde factuelle commune ; le second attribue actual de manière directe.
- [ai.py, lignes 878–927](https://github.com/octolo/python-organizationatlas/blob/76b2ee389e7a0b867119a197f472d52db9651387/python-organizationatlas/src/organizationatlas/extraction/ai.py#L878-L927) : `_add_fact()` déduplique par catégorie/valeur ; `_reconcile_event_modality()` rapproche par libellé et peut marquer une contradiction, sans distinguer deux instances de même type.
- [services/proposals.py, lignes 313–374](https://github.com/octolo/python-organizationatlas/blob/76b2ee389e7a0b867119a197f472d52db9651387/django-organizationatlas/src/django_organizationatlas/services/proposals.py#L313-L374) : les propositions sont encore générées à partir de facts/officers/relations. `_event_is_actual()` exige désormais actual (bon correctif) mais ne vérifie pas l'état de vérification ou de contradiction. Une modalité déclarée actual par un modèle suffit si elle atteint ce chemin.
- [services/proposals.py, lignes 505–625](https://github.com/octolo/python-organizationatlas/blob/76b2ee389e7a0b867119a197f472d52db9651387/django-organizationatlas/src/django_organizationatlas/services/proposals.py#L505-L625) : planification des mandats et actionnaires depuis données historiques ; certains statuts inconnus passent, et l'actionnariat reste lié à un motif lexical et une proximité de nom. La base capital/droits de vote n'est pas propagée.
- [services/proposals.py, lignes 418–490](https://github.com/octolo/python-organizationatlas/blob/76b2ee389e7a0b867119a197f472d52db9651387/django-organizationatlas/src/django_organizationatlas/services/proposals.py#L418-L490) : les claims inconnus peuvent devenir keep_fact, mais les prédicats connus non planifiés sont écartés ; certains faits sont encore exclus parce que leur citation a servi à une autre proposition.

### 3.2 Architecture cible incrémentale

```mermaid
flowchart TD
    D[Représentation documentaire canonique] --> N[NLP : candidats]
    D --> L[LLM : extraction ouverte]
    N --> L
    N --> A[Normalisation en assertions candidates]
    L --> A
    D --> V[Localisation et vérification sémantique]
    A --> V
    V --> R[Réconciliation, identité et instances]
    R --> S[Assertions avec état de validation]
    S --> P[Proposal Engine : assertions uniquement]
    S --> X[Vues de compatibilité facts / officers / relations]
    P --> H[Revue humaine]
    H --> E[Exécution Django contrôlée]
```

Ne pas supprimer brutalement les anciens champs, qui peuvent être consommés ailleurs. Les faire devenir des vues de compatibilité dérivées du modèle d'assertions, et non une deuxième source d'autorité. Pendant la migration, un adaptateur des anciens résultats vers des assertions peut être nécessaire ; un ancien fait sans support suffisant ne doit pas recevoir un statut positif par défaut.

Le planificateur doit recevoir une collection d'assertions structurées réconciliées, pas les listes brutes du NLP/LLM. Tous les chemins d'entrée (entities, officers, stakeholders, claims, extraction structurée BODACC, NLP) passent par ce contrat avant les mutations possibles.

### 3.3 Contrat minimal à faire évoluer à partir d'assertions.py

Conserver des IDs d'entités et d'instances, des relations avec objets typés, la provenance, la polarité, la modalité, le support, la vérification et les dates. Ne pas limiter toutes les connaissances à un sujet/prédicat/objet en chaînes ou à un seul fait par libellé.

Exemple indicatif, à adapter au contrat existant :

```json
{
  "schema_version": "2.0",
  "run_id": "run42",
  "representation_id": "doc42-v1",
  "entities": [
    {"id": "p1", "kind": "person", "label": "Jean Dupont"},
    {"id": "o1", "kind": "organization", "label": "ABC SAS"},
    {"id": "e1", "kind": "event", "type": "general_meeting"},
    {"id": "d1", "kind": "decision", "type": "authorization"},
    {"id": "op1", "kind": "operation", "type": "capital_increase"}
  ],
  "claims": [
    {
      "id": "c1",
      "subject": {"ref": "d1"},
      "predicate": "authorizes",
      "object": {"ref": "op1"},
      "qualifiers": {"organization_ref": "o1", "event_ref": "e1"},
      "polarity": "positive",
      "modality": "actual",
      "origin": "llm",
      "support": "explicit",
      "verification": "supported_by_source",
      "evidence_refs": ["ev1"]
    }
  ]
}
```

c1 représente une autorisation effectivement octroyée si le contexte confirme son adoption ; op1 ne possède aucun claim d'occurrence effective. Les identifiants sont illustratifs. Enregistrer et contrôler la preuve ev1 dans le registre du document concerné.

### 3.4 Règles de promotion et vérification

Quatre concepts ne doivent pas être confondus :

1. **Localisation** : la citation existe dans la version du document.
2. **Support sémantique** : le texte et son contexte soutiennent-ils précisément cette assertion ?
3. **Modalité / polarité** : quel statut le document attribue-t-il à l'événement ou à la relation ?
4. **Validation humaine / application** : le reviewer autorise-t-il l'intégration ? En base, l'opération a-t-elle été effectivement appliquée ?

Le système doit préserver les preuves ambiguës, les contradictions et les informations insuffisantes ; ne pas appeler supported_by_source un simple match de sous-chaîne. Utiliser les états located/unlocated/ambiguous pour la localisation, et unverified/supported_by_source/contradicted/unsupported pour la vérification sémantique. Conserver l'origine et les raisons de la vérification.

- Une source localisée n'est pas nécessairement une preuve logique. Les exemples F01–F05 l'illustrent.
- Une assertion unknown, negative, rejected, conditional, contradicted ou non étayée ne déclenche pas une proposition d'opération réalisée ou détention positive. En revanche, la négation, décision ou autorisation peut être elle-même enregistrée comme fait distinct.
- Une affirmation provenant uniquement d'un LLM ne se valide pas elle-même. Introduire une vérification sémantique indépendante (par exemple NLI ou passe LLM distincte à terme), avec garde-fous déterministes fiables et revue humaine si non concluante. Sans vérificateur de confiance disponible, rester en unverified, ne pas simuler une validation.
- Un LLM en désaccord avec le NLP doit pouvoir invalider ou mettre en attente les candidats concernés. Conserver les affirmations brutes et leurs versions.
- Identifier les contradictions par instance, participants, date, objet et contexte, pas uniquement par libellé. Deux augmentations de capital peuvent être différentes, l'une réalisée et l'autre envisagée.
- Pour toute information nouvelle inconnue du registre Django, générer keep_fact/discovery avec sa preuve, sans faire d'auto-migration. Un prédicat connu mais sans destination ou non attesté ne doit pas disparaître silencieusement.

Ne pas transformer l'absence de preuve positive en preuve de négation. Ne pas confondre document soutenant une assertion et vérité absolue du monde réel.

### 3.5 Garde centralisée et vérification lors de l'application

Créer un point d'entrée de planification métier qui exige des assertions conformes au registre de capacités et traduit uniquement les faits admissibles. Les chemins spécifiques par action doivent vérifier le type, les champs requis, la modalité, la polarité, les preuves et les références. Conserver l'ID du claim, du run et de la preuve dans la proposition.

Sources utiles : [services/proposals.py, lignes 627–670](https://github.com/octolo/python-organizationatlas/blob/76b2ee389e7a0b867119a197f472d52db9651387/django-organizationatlas/src/django_organizationatlas/services/proposals.py#L627-L670). Les gardes actuelles de changement de destination et d'application contrôlent surtout certains statuts, identités et dépendances. Vérifier l'admissibilité de la proposition lors de son application, et après modification de destination ou des champs. Une ancienne proposition devenue obsolète ou un changement keep_fact -> add_event ne doit pas contourner les règles. Préserver une possibilité de revue et correction humaine explicite lorsque nécessaire, avec justification et traçabilité, plutôt qu'un écrasement silencieux.

**Critère de clôture :** les six cas F01–F06 passent en NLP seul lorsque applicable, LLM seul simulé et hybride simulé ; l'admissibilité des opérations résiste aux payloads adverses, et les claims non intégrables restent consultables. Aucun accès ORM arbitraire par le LLM.

---

## 4. P1 — Contrat aiproviders : compatible, à stabiliser sans LLM réel

### 4.1 Conserver l'intégration actuelle

Dans [OrganizationAtlas ai.py, lignes 269–358](https://github.com/octolo/python-organizationatlas/blob/76b2ee389e7a0b867119a197f472d52db9651387/python-organizationatlas/src/organizationatlas/extraction/ai.py#L269-L358), l'appel utilise :

```python
response = chosen.prompt(
    instruction,
    context=context,
    intent=intent,
    output_type="json",
    max_steps=1,
)
```

L'interface est cohérente au commit aiproviders étudié :

- [AIProviderBase.prompt(), lignes 337–423](https://github.com/octolo/python-aiproviders/blob/f3824c0d634bed9befab7bd124d0d3b8989595ee/python-aiproviders/src/aiproviders/providers/__init__.py#L337-L423) accepte instruction, context, max_steps et les kwargs intent/output_type/tier ; retourne une enveloppe result/steps/memory/usage.
- [StructuredChatMixin._parse_content(), lignes 194–216](https://github.com/octolo/python-aiproviders/blob/f3824c0d634bed9befab7bd124d0d3b8989595ee/python-aiproviders/src/aiproviders/providers/chat.py#L194-L216) parse le JSON et peut renvoyer du contenu brut si JSON invalide.
- [Schéma extract](https://github.com/octolo/python-aiproviders/blob/f3824c0d634bed9befab7bd124d0d3b8989595ee/python-aiproviders/src/aiproviders/providers/schemas/extract.schema.json) générique avec result obligatoire et extracted facultatif ; il ne valide pas les champs métier OrganizationAtlas.
- La découverte `get_ai_providers(format="python")` existe et le traçage Django via `record_handle()` est présent.

Cette revue de signatures et de code n'est pas une validation d'exécution end-to-end avec aiproviders, encore moins avec un vrai fournisseur. Les deux dépôts évoluent ; vérifier l'API effectivement installée lorsque le lot est développé.

### 4.2 Quatre défauts de décodage reproduits

Source : [ai.py, lignes 553–568 et 614–647](https://github.com/octolo/python-organizationatlas/blob/76b2ee389e7a0b867119a197f472d52db9651387/python-organizationatlas/src/organizationatlas/extraction/ai.py#L614-L647), `_prompt_payload()`, `_extracted_payload()`, `_merge_extract_payloads()`.

Résultats d'essais isolés :

| Entrée simulée | Observé |
|---|---|
| {"result":{"extracted":{"entities":[],"claims":[]}},"usage":{}} | Extraction reconnue |
| {"result":{"result":{"extracted":{"entities":[],"claims":[]}}}} | Extraction non reconnue |
| {"result":{"extracted":{"entities":"invalid"}}} | Payload non valide accepté avant le filtrage des listes |
| Deux chunks : {"extracted":{"entities":[{"name":"Marie"}]}} et {"unrelated":"unexpected"} | Consolidation {"extracted":{"entities":[{"name":"Marie"}],"officers":[],"stakeholders":[],"claims":[]}}, le second chunk est silencieusement ignoré |

La seconde enveloppe est un scénario de robustesse simulé : il ne faut pas affirmer que le fournisseur réel renvoie obligatoirement cette forme. Se mettre d'accord sur les enveloppes effectivement supportées et les rejeter explicitement lorsqu'elles ne sont pas conformes, plutôt que d'ajouter un parsing récursif arbitraire. Normaliser à une seule forme interne.

Dans `_prompt_chunk()`, un payload simplement non vide peut sortir du mécanisme de retry avant validation de son schéma. Avec plusieurs chunks, un payload invalide peut devenir une extraction consolidée apparemment valide. Une absence de données n'est pas forcément un document sans fait.

### 4.3 Contrat et tests d'intégration sans LLM

- Définir un adaptateur commun pour OrganizationAtlas, avec contrat versionné d'entrée/sortie, modèle/fournisseur réellement utilisé, état et usage.
- Valider les champs de l'extraction avec Pydantic ou un validateur équivalent déjà disponible. En particulier types de listes/objets, modalités, identifiants, preuves, références, valeurs typées et unités.
- Vérifier chaque réponse **avant** de la fusionner ou de la déclarer réussie. Différencier extraction vide conforme, réponse invalide, indisponibilité, timeout, erreur de parsing et chunk incomplet.
- Retenter selon une politique bornée, pas de boucle infinie ; conserver les erreurs et la part de document analysée. Une erreur peut déclencher le fallback NLP clairement identifié mais pas la promotion automatique des candidats.
- Ne pas insérer des règles juridiques dans aiproviders. Sa responsabilité reste transport, modèle, format, erreurs/usage et contrat de réponse générique. OrganizationAtlas définit le schéma sémantique et son contrôle.
- Établir la compatibilité via une dépendance versionnée ou une matrice de versions/commits. Aiproviders étant en évolution, ne pas figer sa structure interne inutilement et ne pas supposer que la dépendance déclarée aiproviders>=0.1.0 couvre toutes les fonctionnalités.
- Tester l'appel end-to-end réel des classes aiproviders installées, en simulant la couche transport (HTTP ou méthode basse de complétion appropriée) : exécuter la vraie construction d'intention et de contexte, le vrai parsing et la vraie enveloppe de retour. Les mocks de chosen.prompt restent utiles pour les unit tests mais ne suffisent pas à vérifier le contrat entre les packages.
- Vérifier les traces Django aiproviders, l'état du modèle réellement choisi (la version actuelle dispose de tiers), les usages et les erreurs. Éviter de partager les secrets, documents confidentiels ou exemples de revue hors périmètre. Un document est toujours une donnée non fiable, jamais une instruction à exécuter.
- Si aiproviders ne prend pas encore en charge le passage d'un schéma spécifique jusqu'au fournisseur, valider côté OrganizationAtlas dans l'immédiat et formaliser l'extension d'API générique séparément. Ne pas inventer un paramètre inexistant ou bloquer la correction sémantique sur cette évolution.

**Critère de clôture :** les enveloppes valides sont décodées de manière cohérente ; les erreurs de chaque chunk sont explicites ; aucun JSON mal formé ne déclenche une écriture ; la CI inclut de vrais tests de contrat des deux bibliothèques sans réseau fournisseur, sans clé API et sans coût LLM.

---

## 5. P1 — Fiabilité des sources et conservation des preuves

### 5.1 Deux anomalies reproduites

**F07 — Décalage des positions après normalisation des espaces**

Texte de page :
```python
page = "Titre   de page\nMarie  Martin est présente."
quote = "Marie Martin est présente."
```

La recherche de citation normalise les espaces et trouve la citation, mais la position calculée dans l'essai était 14, alors que le début dans le texte original est 16. Une position dans la chaîne normalisée n'est pas une position dans la chaîne canonique non normalisée.

**F08 — Citation ambiguë sur une même page**

```python
page = "Jean Dupont. Jean Dupont."
quote = "Jean Dupont"
```

La localisation accepte la citation malgré deux occurrences sur la page 1. La page seule ne résout pas l'ambiguïté.

Points de départ dans la version auditée : `assertions.py` (localisation de la preuve, lignes 105–156), `ai.py` (lignes 968–1011), `engine.py` (lignes 802–864). Retrouver les symboles par leur nom si les fichiers ont évolué.

### 5.2 Correctifs demandés

- Distinguer le texte original produit par la lecture/OCR, le texte canonique et le texte de recherche normalisé. Définir explicitement l'espace de coordonnées de chaque référence.
- Calculer les spans [start, end) dans la représentation canonique versionnée. Conserver une table de correspondance lorsque la normalisation modifie la longueur (espaces, sauts de ligne, Unicode, ligatures, césures, etc.). Ne jamais reporter directement un offset normalisé vers le texte source.
- Vérifier les bornes, le numéro de page, l'identifiant de bloc et la cohérence de la citation avec le texte réellement couvert. Conserver l'extrait affichable non tronqué ainsi que la citation minimale.
- Identifier toutes les occurrences. Si plusieurs correspondent, lever l'ambiguïté par le bloc, le contexte de la résolution ou des offsets valides ; sinon marquer la localisation ambiguë et demander revue.
- Ne pas fabriquer ni compléter une citation. Afficher un contexte de phrase/paragraphe/résolution intelligible, avec les preuves exactes surlignées. Ne pas couper un mot à la limite du contexte.
- Autoriser plusieurs preuves liées à une assertion : par exemple, le texte de la résolution et la mention de son adoption, la présence d'un secrétaire et la date de l'AG. Une preuve peut être sur une autre page ; ne pas concaténer artificiellement des fragments disparates en une fausse citation.
- Une citation effectivement présente reste insuffisante si elle contredit l'assertion proposée. Distinguer existence de la preuve, localisation non ambiguë et soutien sémantique (voir section 3).
- Si le scan OCR ne permet pas de confirmer le nom, les dates, les montants ou la modalité, conserver l'incertitude et rendre visible la page d'origine plutôt que compléter avec le LLM.
- Vérifier les preuves et recalculer la couverture documentaire après fusion ; ne pas reprendre aveuglément les métadonnées indiquées par le LLM.

### 5.3 Historique documentaire

Associer chaque proposition à la version de document, de représentation canonique et d'extraction qui l'a produite. Une ré-OCR ou une modification du canonicaliseur ne doit pas rendre les preuves d'une ancienne décision inaccessibles. Conserver le hash et une référence durable de la représentation, des preuves et de la décision de validation ; prévoir une stratégie de rétention des artefacts techniques lourds séparée de l'historique métier.

Tests : espaces multiples, Unicode composé/décomposé, césures, dernière phrase de page, citations répétées sur une même page et entre pages, preuve traversant des blocs, offsets hors limites, OCR incertain, réextraction après modification du texte, résolution suivie d'un résultat de vote contradictoire.

**Critère de clôture :** toute preuve promue est retrouvable sur la bonne version du document et ses positions permettent effectivement de surligner le texte attendu. Une preuve ambiguë n'est pas déclarée certaine.

---

## 6. P1 — Modèle d'identité, relations et application Django

Les améliorations de résolution d'identité et de groupes transactionnels existent déjà. Ne pas les remplacer en bloc. Les points suivants sont des risques identifiés par lecture du code et doivent être confirmés par des tests Django, à la différence des reproductions Python isolées de la section 2.

### 6.1 Une personne, plusieurs qualités

Points à examiner dans `services/proposals.py` : `_person_proposals` (376–415), `_identity_supported` (683–710), `_propagate_identity` (1367–1393).

- La clé personne semble encore dépendre de la qualité owner/officer et du nom. Une même personne peut donc être traitée comme plusieurs identités.
- La propagation par nom normalisé risque de relier deux homonymes. Une fonction existante dans la société ne constitue pas un identifiant unique.
- Préférer une identité neutre (personne physique ou morale), distincte de ses rôles, mandats, participations et présences. Réutiliser les modèles existants dans la mesure du possible ; ne pas créer un deuxième référentiel concurrent.
- Les mentions d'un même acteur peuvent partager un identifiant local à l'extraction. Le rapprochement avec une fiche existante doit rester une opération explicite, traçable et scoped à l'organisation autorisée.
- Si l'identité est ambiguë, proposer les candidats à l'utilisateur ou une création distincte, sans fusion automatique. Ne propager la décision qu'aux assertions liées au même identifiant de mention/entité résolue, jamais à tous les noms identiques.
- Ne pas déduire qu'une personne est actionnaire ou administrateur parce qu'elle assiste à une AG, qu'elle est invitée ou qu'elle signe le PV.
- Une présence, un rôle de secrétaire de séance et un mandat social sont trois relations distinctes, avec temporalité et preuve propres. Ne jamais inventer un mandat permanent pour représenter une présidence de séance.

### 6.2 Résolutions, événements et relations : identité des instances

Points à examiner : `_officer_proposals` (505–565), `_stakeholder_proposals` (568–625), `_matching_event_values` (1091–1113), `_depends_on` (1248–1255).

- Une date identique et un type d'événement identique ne suffisent pas toujours à identifier l'instance. Deux résolutions ou deux nominations peuvent avoir lieu le même jour, dans le même PV.
- Introduire les identifiants locaux nécessaires pour distinguer AG, résolution, vote, opération, mandat et personne. Les relations doivent référencer ces identifiants, pas uniquement un nom, une date ou une catégorie.
- Conserver les liens entre proposition de création de personne, proposition de mandat, proposition de résolution et événement. Une proposition dépendante ne peut être appliquée tant que son référent requis n'est pas résolu.
- Un vote adopté, un effet juridique déclaré et l'exécution matérielle d'une opération sont des assertions distinctes ; leurs dates peuvent différer.
- Maintenir une distinction entre droits de vote et part du capital, entre projet de cession et cession effective, entre autorisation et réalisation, entre actionnaire direct et indirect.
- Si le schéma métier actuel ne sait pas ranger un fait confirmé, le soumettre comme assertion non mappée à classer. Ne pas déformer son sens pour le stocker dans un modèle existant.

### 6.3 Propositions obsolètes et décisions immuables

Points à examiner : `get_or_create` dans le cycle de création des propositions (276–310), `_delete_pending_proposals` (236–240) et la logique de reset/recherche/extraction.

L'ancien résultat peut persister lorsque la même clé est utilisée par une nouvelle extraction alors que sa modalité, sa preuve ou son payload a changé. Vérifier également si la remise à zéro de `search_data` rend les preuves d'anciennes propositions inaccessibles.

Mettre en place une sémantique explicite de réextraction :

| État actuel | Nouvelle extraction | Comportement attendu |
|---|---|---|
| En attente | Contenu et preuve inchangés | Réutilisation légitime, traçabilité |
| En attente | Contenu, preuve ou statut modifié | Nouvelle révision ou supersession ; ancienne proposition non applicable |
| En attente | Fait non retrouvé ou devenu incertain | Marquer obsolète/à revoir ; ne pas le maintenir comme prêt à appliquer |
| Appliquée | Fait inchangé | Ne pas rejouer l'opération |
| Appliquée | Fait contredit ou corrigé | Nouvelle proposition explicite de correction ; aucune annulation silencieuse |
| Rejetée | Même fait | Préserver le rejet et son historique ; réouverture explicite si justifiée |

- Ne pas utiliser une simple empreinte globale pour confondre deux personnes ou deux instances d'événement. Inclure les référents, la nature du fait et son périmètre ; séparer l'identité du fait et la version de son contenu.
- Préserver l'identifiant et le contexte d'une décision validée, ses données avant/après, son auteur et ses preuves. Les données de preuve anciennes ne sont pas un cache jetable.
- Vérifier à nouveau pendant l'application que la proposition est encore applicable, que ses dépendances et referents existent, que l'utilisateur dispose des droits et qu'aucune donnée concurrente n'a changé de manière conflictuelle.
- Préserver les transactions par groupe déjà ajoutées et tester rollback, double clic/application concurrente, rejet d'une dépendance, réextraction entre prévisualisation et validation. Les données métier ne doivent pas être écrites lors de la seule extraction.
- Ne pas modifier automatiquement les données en base pour réparer d'anciennes erreurs : faire un rapport de détection et, si nécessaire, générer des propositions correctives soumises à revue.

### 6.4 Scénarios de validation métier

1. Un PV cite Marie Martin, secrétaire de séance, puis décide sa nomination en tant qu'administratrice à compter d'une date ultérieure. Une seule fiche personne, deux assertions de qualité différentes ; le mandat porte sa véritable date d'effet.
2. Deux personnes se nomment Jean Dupont. Le choix de l'une n'est pas propagé à l'autre sans preuve de coréférence.
3. Deux nominations le même jour pour des personnes différentes : deux instances correctement liées aux résolutions.
4. Le rejet d'une résolution de nomination n'entraîne aucun mandat, même si la personne est citée dans le texte.
5. Le même PV réextrait après un changement de modalité ne propose plus l'ancienne opération comme applicable ; une décision antérieure demeure consultable.
6. La réexécution d'une proposition appliquée ne crée aucune seconde relation ni opération.

---

## 7. P1/P2 — Observabilité, cache, métadonnées et préparation du benchmark

### 7.1 Cache et mode shadow

Points de départ : `services/extraction.py`, lignes 39–75 (cache/force), 367–373 (empreinte shadow), 454–470 (contrôle du fournisseur). Ce sont des points de vigilance relevés par lecture du code, à vérifier sur la branche actuelle.

- Le cache ne doit jamais masquer le changement de version du contrat, du mode, du fournisseur, du modèle, du prompt ou des options d'extraction susceptibles de modifier le résultat.
- Définir des empreintes versionnées séparées pour la représentation canonique, les candidats NLP, l'analyse LLM et la planification métier. Inclure uniquement les entrées pertinentes à chaque étage ; exclure les secrets.
- Stocker le modèle effectivement utilisé et pas seulement celui demandé. En cas de sélection dynamique par aiproviders, de fallback ou de retry, conserver la provenance réelle du résultat. Si l'identité du modèle n'est pas déterminable, éviter de servir un résultat comme s'il était produit par le nouveau modèle.
- La réextraction forcée doit avoir une sémantique documentée : invalider le cache pertinent, sans supprimer les preuves historiques ou les décisions.
- Le shadow compare des résultats produits sans modifier les données métier, ni publier de nouvelles propositions applicables à l'insu de l'utilisateur. Séparer exécution principale et observations shadow, y compris les erreurs.
- Tester les changements indépendants de prompt, schéma, fournisseur, modèle, seuil, version NLP et preuve. Vérifier que le cache reste réutilisable lorsque les entrées pertinentes sont identiques.

### 7.2 Métadonnées proportionnées

Ne pas confondre les métadonnées brutes issues des outils PDF/OCR/NLP avec des assertions métier.

| Niveau | Contenu à conserver | Usage |
|---|---|---|
| Document et lecture | hash, pages, statut, moteur/versions, qualité OCR, partie non lue | Reproductibilité et diagnostic |
| Canonique | texte complet, pages/blocs, spans stables, liens utiles avec l'image | Entrée homogène et preuve |
| Candidats NLP | entités, dates, relations candidates, indices et raisons utiles | Contexte ciblé pour l'analyse IA |
| Assertions | faits, modalités, preuves, conflits, données structurées | Décision métier |
| Propositions | cible, opération, dépendance, justification, statut | Validation humaine |
| Diagnostic détaillé | tokens, structure intermédiaire, sorties brutes volumineuses | Debug optionnel et rétention contrôlée |

- Préserver le texte complet produit par la lecture, même si aucun fait n'a été extrait. Ne pas en déduire qu'il faut conserver chaque sous-objet technique dans la base métier.
- Donner la priorité aux omissions significatives : pages ignorées, OCR faible, section sans analyse, candidats non retenus, sorties LLM incomplètes, assertions non mappées.
- Transmettre au LLM le texte canonique avec identifiants de blocs et candidats NLP utiles, pas des milliers de métadonnées techniques indifférenciées. Pour le découpage des longs documents, garantir la couverture et garder les associations entre sections, votes et dates.
- Définir une politique explicite de rétention et de protection des données de diagnostic ; éviter les données personnelles et le texte complet des PV dans les logs applicatifs généraux.
- Les données conservées pour justifier une décision ne doivent pas être supprimées par un nettoyage de cache.

### 7.3 Benchmark LLM à préparer maintenant, exécuter plus tard

En attendant la stabilisation de python-aiproviders, construire le corpus gold et les outils de mesure. Le benchmark réel constitue une étape distincte : non réalisé à ce jour.

Corpus anonymisé ou synthétique, avec PDF natifs, scans de qualité variable, PV et annonces légales hétérogènes, documents inconnus, documents longs et exemples mixtes. Annoter la vérité attendue au niveau de chaque assertion : acteurs, référents, modalité, polarité, preuve, dates, type juridique, valeur, unité, action métier autorisée et action à interdire.

Mesures séparées :
- précision et rappel des assertions et des propositions ;
- taux de faux positifs sur faits niés, futurs, autorisés, rejetés ou conditionnels ;
- exactitude des dates, relations d'identité, unités et bases de participation ;
- validité des preuves, ambiguïtés et couverture du texte ;
- taux de réponse invalide, d'abstention et de fallback ;
- latence, tokens et coût lorsque le fournisseur réel est testé.

Comparer NLP seul, LLM seul et hybride sur le même corpus, avec modèle et prompt versionnés. Ne jamais assimiler une extraction vide à une extraction juste sans comparer au gold. Vérifier également l'effort humain de revue. Les seuils de qualité globale doivent être convenus après une baseline ; en revanche, aucun cas critique de la suite F01–F08 ne doit conduire à une écriture erronée.

Préparer une commande de benchmark reproductible, désactivée par défaut, compatible avec aiproviders, et ne nécessitant de clé API que pour le mode live explicitement demandé. Fixer un budget et des limites de taille avant activation. La CI reste sans appel réel.

---

## 8. Ordre de réalisation et critères de validation

| Lot | Priorité | Livraison | Critère de sortie |
|---|---|---|---|
| A | P0 | Tests rouges F01–F06, assertions consommées par le planificateur, garde de factualité commune | Tous les chemins NLP/LLM/hybride empêchent les promotions incorrectes |
| B | P0/P1 | Validation structurelle du contrat, fusion sûre et gestion explicite des erreurs | Payloads invalides et chunks perdus détectés ; fallback traçable |
| C | P1 | Spans corrects, citations ambiguës, preuves versionnées | F07–F08 et tests Unicode/OCR passent |
| D | P1 | Identités et instances métier, dépendances, supersession | Tests Django multi-faits, homonymes, réextraction et concurrence passent |
| E | P1/P2 | Contrat aiproviders réel simulé, cache, shadow, diagnostic | Tests d'intégration sans réseau et sans API réelle |
| F | P2 | Corpus gold, script de benchmark | Reproductible avec fixtures ; benchmark réel laissé à une activation ultérieure |

La correction peut être réalisée en plusieurs PR cohérentes. Ne pas déclarer la mission achevée uniquement parce qu'une partie des lots est livrée ; lister explicitement les restes à faire et les blocages justifiés. Les dépendances d'architecture entre lots peuvent conduire à modifier cet ordre, mais pas à abandonner les critères.

### Matrice de tests minimale à ajouter

Les noms ci-dessous sont descriptifs ; utiliser les conventions de la suite existante.

| Test / famille | Profil | Invariant |
|---|---|---|
| F01 – unknown mandate | Python + Django | Pas de proposition applicable de mandat |
| F02 – rejected officer | Python + Django | Le canal legacy officers ne contourne pas le contrôle |
| F03 – delegated capital increase | Python + Django | Autorisation distincte de réalisation |
| F04 – negated ownership | Python + Django | Pas d'actionnariat positif déduit de la négation |
| F05 – capital vs voting rights | Python + Django | Deux bases distinctes, pas deux participations capitalistiques |
| F06 – actual/hypothetical/negated AG | Python | Factualité distinguée, PV positif correctement traité |
| F07 – normalized quote offsets | Python | La source réelle est surlignée, pas l'index normalisé |
| F08 – repeated quote | Python | Désambiguïsation ou abstention |
| Enveloppe valide/invalide | Python | Normalisation contrôlée, schéma vérifié |
| Chunk invalide ou perdu | Python | Couverture partielle et erreur visibles |
| Conflit NLP/LLM | Python + Django | Aucun moteur ne décide seul en cas de contradiction non résolue |
| LLM absent ou aiproviders non installé | Python + Django | Mode NLP utilisable, mode réel correctement identifié |
| Adaptateur aiproviders, transport simulé | Python + Django | Vrai contrat des bibliothèques vérifié |
| Même personne, rôles multiples et homonymes | Django | Référents exacts et absence de duplication ou fusion abusive |
| Résolutions multiples le même jour | Django | Instances et votes non confondus |
| Réextraction puis validation d'une ancienne proposition | Django | Ancienne version non applicable, décision historique préservée |
| Application en groupe/concurrence | Django | Atomicité, idempotence, contrôle des droits |
| Extraction de fait nouveau non mappé | Python + Django | Fait conservé à classer, aucune écriture arbitraire |
| Cache et shadow | Django | Changement de configuration détecté, absence d'effets de bord |
| Scan / texte natif / document inconnu | Profil complet | Même contrat canonique, incertitudes conservées |

Réexécuter la CI existante pour Python minimal et complet, versions Python et Django supportées, lint, tests de migrations si applicable, sécurité, build et installation des wheels. Conserver les skips existants justifiés et expliquer tout nouveau skip.

---

## 9. Rapport attendu de Grok après réalisation

Fournir au propriétaire du dépôt :

1. Commit de départ réellement vérifié, branche et liste des commits/PR correctifs.
2. Tableau de chaque anomalie : état initial, reproduction, cause réelle, fichiers modifiés, test de régression, résultat, état final.
3. Une description du chemin réellement emprunté par les assertions jusqu'à la validation humaine et à l'écriture Django. Montrer notamment où le passage direct par les anciens champs a été supprimé ou sécurisé.
4. Contrat OrganizationAtlas ↔ aiproviders, versions testées, exemples des réponses prises en charge, comportement d'erreur, absence d'appel LLM réel.
5. Modifications des modèles et migrations, le cas échéant : impact, compatibilité des données, stratégie de retour arrière et contrôles. Ne pas déployer sur une base de production dans le cadre de ce travail.
6. Résultats de tests exacts et limites restantes. Distinguer ce qui est couvert par test unitaire, intégration Django, contrat simulé, OCR et futur benchmark live.
7. Liste des actions restant à faire lorsque python-aiproviders sera stabilisé. Ne pas transformer une inconnue du fournisseur réel en affirmation de réussite.
8. Exemples avant/après : autorisation d'augmentation de capital, nomination rejetée, personne avec plusieurs rôles, capital/droits de vote, citation avec espaces normalisés.

### Rappel final à l'agent de développement

Le but n'est pas d'ajouter davantage de règles spécifiques à chaque type de PV. Le but est de garantir l'intégrité de la chaîne : texte → assertions prouvées et qualifiées → résolution des entités et instances → propositions révisables → validation humaine → écriture transactionnelle.

Le succès n'est ni le nombre de métadonnées ni le nombre de propositions générées : c'est leur capacité à représenter les faits hétérogènes sans inventer des opérations, à expliquer la source exacte de chaque proposition, et à refuser une écriture lorsque la factualité ou le rattachement reste incertain.

Ne pas simplifier artificiellement le schéma en supprimant des faits réels utiles. Conserver les assertions non mappées et incertaines à part, de façon à pouvoir les exploiter ultérieurement. Faire évoluer les mécanismes génériques avant de multiplier les expressions régulières ou les branches spécifiques aux documents.

**L'intégration doit rester utilisable sans IA, compatible avec aiproviders et prête à être évaluée avec un LLM réel ultérieurement.**
