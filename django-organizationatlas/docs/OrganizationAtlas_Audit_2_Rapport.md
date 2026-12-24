# Rapport Audit 2 — OrganizationAtlas

## 1. Révision, branche, commits

- Dépôt : `python-organizationatlas`
- Branche : `main`
- Commit de départ vérifié : `76b2ee389e7a0b867119a197f472d52db9651387`
- Commits / PR correctifs : aucun. Le travail est local et non commité, conformément à la consigne de ne pas committer tant que ce n’était pas demandé.

## 2. Anomalies

| Anomalie | État initial | Reproduction | Cause réelle | Fichiers | Test | Résultat | État final |
|---|---|---|---|---|---|---|---|
| F01 mandat unknown | Promotion possible via claims unknown | `Jean Dupont pourrait être nommé président.` | Garde de factualité absente ; le NLP ne conservait même pas l’assertion | `factuality.py`, `ai.py`, `proposals.py`, `assertions.py` | `test_extraction_audit2_factuality.py`, `test_proposal_audit2_factuality.py`, gold F01 | NLP conserve `appointed_as` unknown/unsupported, sans officier | Corrigé, pas d’écriture |
| F02 nomination rejetée | Canal `officers` contournait le contrôle | Liste officers + source rejetée | `_merge_officer` et planificateur lisaient officers sans garde commune | `ai.py`, `factuality.py`, `proposals.py` | F02 Python + Django | Aucun `add_officer` | Corrigé |
| F03 autorisation | Augmentation stockée `actual` | Entité LLM `actual` sur une autorisation | Modalité déclarée suffisait | `factuality.py`, `ai.py`, `engine.py` | F03 Python + Django | Autorisation distincte de réalisation | Corrigé |
| F04 détention niée | `add_stakeholder` 25 % | Stakeholders LLM sur une négation | Pas de polarité / négation | `factuality.py`, `assertions.py` | F04 | Pas de détention positive | Corrigé |
| F05 capital / votes | Deux participations capital sans base | Stakeholders 25/40 | Base non propagée | `assertions.py`, `proposals.py` | F05 | Capital proposé, votes en `keep_fact` | Corrigé |
| F06 AG | Titre ou mention = `actual` | `event_modality` trop large | Preuve positive non exigée | `engine.py`, `factuality.py` | F06 | unknown / non réalisé / PV tenu distingués | Corrigé |
| F07 offsets | Index normalisé reporté tel quel | Espaces multiples | Pas de table de correspondance | `assertions.py` | `test_extraction_audit2_evidence.py` | Span `[16, 43)` sur le texte original | Corrigé |
| F08 citation répétée | Première occurrence acceptée | `Jean Dupont. Jean Dupont.` | Ambiguïté non détectée | `assertions.py` | evidence tests | `location_status=ambiguous` | Corrigé |
| Enveloppes / chunks | JSON invalide ou chunk perdu fusionné | Payloads simulés | Validation après fusion | `ai.py` | `test_extraction_audit2_contract.py` | Erreur explicite, fallback tracé | Corrigé |
| Identités / instances | Clé liée au rôle, homonymes fusionnables | Multi-rôles, deux Jean Dupont, deux AG le même jour | Identité non neutre, empreinte trop large | `proposals.py` | `test_proposal_audit2_identity.py` | Une fiche, homonymes non propagés, instances distinctes | Corrigé sans migration |
| Cache / shadow | Empreinte globale incomplète | Changement modèle/prompt | Cache ne séparait pas les étages | `extraction.py` | `test_extraction_audit2_cache.py` | Invalidation par étage ; shadow isolé | Corrigé |

## 3. Chemin des assertions jusqu’à l’écriture Django

1. Lecture → représentation canonique versionnée.
2. NLP et/ou LLM → fusion.
3. `finalize_assertions()` produit claims, preuves, ids, localisation et une passe `verification.py` indépendante de l’origine extracteur. Les faits, relations, officiers et mentions de mandat bloquées sont adaptés en claims s’ils manquent. Les sujets de participation sont renseignés quand une seule personne est nommée dans la citation.
4. Le planificateur `_proposal_rows()` appelle `_assertions_for_planning()` puis ne promeut que des claims :
   - événements : claims `mentioned`, hors conflit NLP/LLM, hors `contradicted`/`unsupported`, citation localisée ; la date vient d’un claim `dated` / `occurred_on` ;
   - mandats : claims `holds_role` / `appointed_as` / `served_as`, hors relation non résolue ;
   - participations : claims `holds_stake`.
5. Les listes `facts` / `officers` / `relations` sont des vues de compatibilité filtrées à partir des claims vérifiés. Elles ne sont plus une source d’autorité pour une proposition opérationnelle. Les faits non mappés restent en `keep_fact`.
6. Revue humaine. À l’application, `_ensure_applicable()` revérifie modalité, vérification, localisation, identité et dépendances.
7. Écriture transactionnelle seulement après acceptation.

Le passage direct officers/facts → proposition a été retiré du planificateur. Un ancien résultat sans claims est d’abord adapté en assertions.

## 4. Contrat OrganizationAtlas ↔ aiproviders

- Version testée : aiproviders **0.5.0** local. Le fichier `COMPAT_0.6.0.md` indique que le paquet reste en 0.5.0 tant qu’une release n’est pas autorisée.
- Appel : `provider.prompt(..., intent="extract", output_type="json", max_steps=1)`.
- Enveloppes acceptées : `result.extracted`, `result.result.extracted` décodé une fois, champs listes d’objets.
- aiproviders rejette un JSON extract sans `result`.
- Transport simulé : `OpenAIProvider._complete_chat`. Aucun appel réseau, aucune clé, aucun coût.
- Modèle par défaut observé : `gpt-4.1`. Si le modèle n’est pas déterminable, le cache IA n’est pas servi comme courant.
- Erreurs : indisponibilité, payload invalide, chunk incomplet → fallback NLP identifié, sans promotion automatique.

## 5. Modèles et migrations

Aucune migration. L’impact identité / preuves persistantes est dans `OrganizationAtlas_Audit_2_Impact_migration_identite.md`.

- `OrganizationAtlasPerson.officer_or_owner` reste obligatoire.
- La provenance des propositions reste dans le payload JSON.
- Les propositions appliquées ou rejetées ne sont pas effacées.

## 6. Tests

Environnement local principal : venv Python 3.14, Django 5.2.20, aiproviders 0.5.0. Contrôle CI-like aussi exécuté sous Python 3.12.16 / Django 5.2.20.

| Suite | Résultat | Couverture |
|---|---|---|
| Python 3.14 | 250 réussis, 6 ignorés | unitaire + contrat simulé |
| Django 3.14 | 403 réussis, 2 ignorés, 21 warnings URLField | intégration Django |
| Python 3.12 | 250 réussis, 6 ignorés | même suite minimale |
| Django 3.12 | 403 réussis, 2 ignorés, 21 warnings | même suite |
| `ruff check` | OK | lint |
| `manage.py check` | OK | Django |
| Benchmark gold NLP | `critical_failures: []` | fixtures, sans live |

Skips Python justifiés : spaCy, dateparser, ocrmypdf absents du profil minimal. Skips Django : dépendances optionnelles (`celery`, `django_aiproviders`) selon les tests existants.

Non exécuté ici : Python 3.11, profil OCR/spaCy complet, bandit/pip-audit/wheels GitHub, benchmark LLM live.

Le benchmark gold NLP atteint F1 1.0 sur les 13 cas du corpus, sans écriture interdite. Les seuils live restent à fixer après baseline LLM.

## 7. Reste à faire quand aiproviders sera stabilisé / hors de ce lot

- Rejouer le contrat contre la version réellement publiée.
- Vérifier modèle réellement choisi, retry, fallback, usage et coût sur fournisseur live.
- Lancer `--live --max-cost` : aucune clé n’est configurée ici, aucun appel payant n’a été fait.
- Migration d’identité / preuves, seulement après décision explicite.
- Passe sémantique NLI ou LLM distincte : la vérification actuelle est déterministe et fondée sur la citation ; une assertion non concluante reste `unverified`.
- Commit, PR et CI GitHub.

## 8. Exemples avant / après

**Autorisation d’augmentation de capital.** Source gold : l’assemblée autorise une augmentation de capital. Avant : événement `actual` proposable. Après : modalité `authorized`, pas d’`add_event`.

**Nomination rejetée.** « La nomination de Jean Dupont comme président est rejetée. » Avant : officier appointed. Après : événement `nomination` rejected, claim `holds_role` unknown, aucun officier.

**Personne à plusieurs rôles.** « M. Jean Dupont, directeur général. M. Jean Dupont détient 25 % du capital. » Une identité, un mandat et une participation distincts.

**Capital / droits de vote.** 25 % capital et 40 % votes : deux claims `holds_stake` avec bases `capital` et `voting_rights`. Seul le capital peut devenir `add_stakeholder`.

**Citation avec espaces normalisés.** Page `Titre   de page\nMarie  Martin est présente.` Quote `Marie Martin est présente.` → span original `[16, 43)`, plus l’index de la chaîne repliée.

**Citation répétée.** `Jean Dupont. Jean Dupont.` → `ambiguous`, pas de localisation certaine.
