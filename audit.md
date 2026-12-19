# Audit statique — reste

Date : 2026-12-17

Les écarts bloquants (code mort, complexité ≥ 21 / rang D, maintenabilité rang C, xenon) sont sous seuil. Ce fichier ne garde que ce qui est encore ouvert ou toléré.

Les champs texte `source`, `country_code`, `short_denomination` et `website` n'acceptent plus `NULL` ; `0001_initial` les reflète déjà.

Le refresh a été découpé (`services/refresh.py`, `refresh_common.py`, `refresh_merge.py`, `refresh_address.py`) pour ramener les D et le MI C de l'ancien monolithe.

---

## Complexité sous le seuil (rang C, CC 11 à 20 — xenon OK)

| CC | Symbole |
|---|---|
| 20 | `OrganizationAtlasData.save` |
| 19 | `_upsert_data` |
| 14 | `AddOrganizationDataForm.__init__`, `OrganizationAtlasOrganizationAdmin._save_added_data` |
| 13 | `_reconcile_data_values`, `import_reference_rows` |
| 12 | `_save_history_row`, `import_reference_from_path`, `InpiProvider._extract_companies` |
| 11 | `_category_urls`, `Command.handle` (refresh), `OrganizationAtlasReference.save` |

D'autres blocs sont en rang B entre 6 et 10. MI fichier : plusieurs **B** (10–19), aucun **C**.

---

## Ruff, non retenu comme défaut métier

| Nombre | Règle | Lecture |
|---|---|---|
| 141 | RUF012 | Listes mutables des classes admin et modèles. Idiome Django |
| 45 | I001 | Imports non triés |
| 3 | RUF022 | `__all__` non trié |
| 41 | ARG002 | Arguments de signature imposés (`request` admin, `raw` / `kwargs` des providers) |
| 1 | B018 | `self.typed_value` dans `models/data.py` : l'accès sert à valider |
| 3 | DJ012 | Ordre des membres de modèles (`feature`, `data`, `reference`) |
| 1 | PLR0911 | `typed_value` |
| 8 | PLR0913 | Signatures à plusieurs arguments (`_build_address_str`, merge refresh, etc.) |
