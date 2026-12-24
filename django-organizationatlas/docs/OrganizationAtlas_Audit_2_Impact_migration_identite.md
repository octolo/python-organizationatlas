# Impact d'une migration d'identité et de preuves persistantes

Ce document présente l'impact d'une migration structurante. Aucune migration n'est appliquée ici.

## État actuel

- `OrganizationAtlasPerson.officer_or_owner` reste obligatoire (`officer` ou `owner`).
- Les propositions d'extraction sont uniques par `(content_type, object_id, fingerprint)`.
- La provenance (`representation_id`, `file_hash`, `engine_version`, `rule_version`, `run_id`, `claim_id`, `evidence_id`) est conservée dans le payload JSON, sans colonnes dédiées.
- Les identités locales (`identity_key`, `mention_id`) vivent aussi dans le payload.
- Les propositions appliquées ou rejetées ne sont pas effacées.

## Pourquoi une migration n'est pas faite maintenant

Le plan Audit 2 demande de présenter l'impact avant tout changement de schéma. Une migration toucherait des fiches déjà en production et l'historique de validation.

## Choix possibles

1. **Identité neutre.** Ajouter un identifiant de personne indépendant de `officer_or_owner`, puis dériver officer/owner des mandats et participations. Compatibilité : conserver le champ actuel, le remplir comme aujourd'hui, et ne plus s'en servir comme clé d'identité.
2. **Preuves persistantes.** Ajouter sur la proposition des colonnes `representation_id`, `file_hash`, `engine_version`, `run_id`. Compatibilité : recopier le payload existant, garder le JSON, ne pas supprimer les anciennes preuves.
3. **Rétention.** Séparer les artefacts lourds (représentation, traces IA) de l'historique métier. Une purge de cache ne doit pas rendre une décision appliquée ou rejetée injustifiable.

## Stratégie de retour arrière

- Ne pas réécrire les propositions appliquées ou rejetées.
- Ajouter les colonnes en nullable, backfill depuis le payload, puis seulement ensuite durcir les contraintes.
- En cas d'échec, les colonnes nouvelles peuvent être ignorées tant que le payload reste la source de lecture.

## Contrôles avant migration

- Inventaire des personnes dont `officer_or_owner` ne correspond plus au rôle réel.
- Inventaire des propositions sans `representation_id` dans le payload.
- Vérifier qu'aucune migration n'efface `search_data` utile à une décision historique.
