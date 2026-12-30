import json
import re
from typing import Any, cast
from urllib.parse import quote

import requests

from organizationatlas.providers import remember_reference_lookup

from . import OrganizationAtlasFranceProvider, resume, text
from ._bodacc import bodacc_pdf

_BODACC_DATASERVICE = "api-bulletin-officiel-des-annonces-civiles-et-commerciales-bodacc"
_PAGE_SIZE = 100
_FRENCH_MONTHS = {
    "janvier": 1,
    "fevrier": 2,
    "février": 2,
    "mars": 3,
    "avril": 4,
    "mai": 5,
    "juin": 6,
    "juillet": 7,
    "aout": 8,
    "août": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "decembre": 12,
    "décembre": 12,
}


class EntdatagouvProvider(OrganizationAtlasFranceProvider):
    name = "entdatagouv"
    display_name = "data.gouv.fr"
    description = "French open data platform for public entities and datasets"
    required_packages = ["requests"]
    config_keys = ["BASE_URL", "DATAGOUV_URL"]
    config_defaults = {
        "BASE_URL": "https://recherche-entreprises.api.gouv.fr",
        "DATAGOUV_URL": "https://www.data.gouv.fr",
    }
    documentation_url = "https://www.data.gouv.fr/api"
    site_url = "https://www.data.gouv.fr"
    status_url = None
    priority = 2

    fields_associations = {
        "denomination": ["nom_raison_sociale", "nom_complet"],
        "reference": ["complements.identifiant_association", "siren", "siege.siren", "siege.siret"],
        "siren": "siren",
        "siret": "siege.siret",
        "nic": ["siege.nic", "nic"],
        "rna": ["complements.identifiant_association", "id_association"],
        "ape": ["siege.activite_principale", "activite_principale"],
        "legalform": "nature_juridique",
        "category": "categorie_entreprise",
        "slice_effective": "siege.tranche_effectif_salarie",
        "since": ["date_creation", "date_creation_entreprise"],
        "address": (
            "siege.numero_voie",
            "siege.type_voie",
            "siege.libelle_voie",
            "siege.code_postal",
            "siege.libelle_commune",
            "matching_etablissements.0.numero_voie",
            "matching_etablissements.0.type_voie",
            "matching_etablissements.0.libelle_voie",
            "matching_etablissements.0.code_postal",
            "matching_etablissements.0.libelle_commune",
        ),
    }

    _SIEGE_KEYS = ["siege.numero_voie", "matching_etablissements.0.numero_voie"]
    _TYPE_KEYS = ["siege.type_voie", "matching_etablissements.0.type_voie"]
    _LIBELLE_KEYS = ["siege.libelle_voie", "matching_etablissements.0.libelle_voie"]
    _CP_KEYS = ["siege.code_postal", "matching_etablissements.0.code_postal"]
    _COMMUNE_KEYS = ["siege.libelle_commune", "matching_etablissements.0.libelle_commune"]
    _REPETITION_KEYS = ["siege.indice_repetition", "matching_etablissements.0.indice_repetition"]

    def _get_address_parts(self, data: dict[str, Any]) -> tuple:
        return (
            self._get_nested_value(data, self._SIEGE_KEYS),
            self._get_nested_value(data, self._TYPE_KEYS),
            self._get_nested_value(data, self._LIBELLE_KEYS),
            self._get_nested_value(data, self._CP_KEYS),
            self._get_nested_value(data, self._COMMUNE_KEYS),
        )

    def get_normalize_is_headquarters(self, data: dict[str, Any]) -> bool:
        siege = data.get("siege")
        if not isinstance(siege, dict):
            return False
        return any(
            siege.get(key) not in (None, "")
            for key in (
                "numero_voie",
                "type_voie",
                "libelle_voie",
                "code_postal",
                "libelle_commune",
            )
        )

    def _repetition(self, data: dict[str, Any]) -> Any:
        return self._get_nested_value(data, self._REPETITION_KEYS)

    def get_normalize_address_line1(self, data: dict[str, Any]) -> str | None:
        nv, tv, lv, _, _ = self._get_address_parts(data)
        return self._street_line(nv, tv, lv, self._repetition(data))

    def get_normalize_address_json(self, data: dict[str, Any]) -> dict[str, Any] | None:
        return self._build_address_json(
            *self._get_address_parts(data),
            repetition=self._repetition(data),
            sorting_code=self._get_nested_value(
                data,
                ["siege.cedex", "matching_etablissements.0.cedex"],
            ),
        )

    def get_normalize_address(self, data: dict[str, Any]) -> str | None:
        return self._build_address_str(*self._get_address_parts(data), repetition=self._repetition(data))

    def _call_api(self, url: str) -> dict[str, Any]:
        response = requests.get(url, timeout=10)
        response.raise_for_status()
        return cast("dict[str, Any]", response.json())

    def search_organization(self, query: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        if not query:
            return []
        url = f"{self._get_config_or_env('BASE_URL')}/search?q={quote(query)}"
        data = self._call_api(url)
        return cast("list[dict[str, Any]]", data.get("results", []))

    def _get_url_by_reference(self, code: str) -> str | None:
        code_type = self._detect_code_type(code)
        if not code_type:
            return None
        code_clean = re.sub(r"[\s-]", "", code)
        if code_type in ("siren", "siret", "rna"):
            return f"{self._get_config_or_env('BASE_URL')}/search?q={code_clean}"
        return None

    @remember_reference_lookup
    def search_organization_by_reference(self, code: str, raw: bool = False, **kwargs: Any) -> dict[str, Any] | None:
        if not code:
            return None
        url = self._get_url_by_reference(code)
        if url is None:
            return None
        data = self._call_api(url)
        results = data.get("results", [])
        return results[0] if results else None

    def get_legal_publications(self, code: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        siren = self._siren_from_code(code)
        if not siren:
            return []
        records = self._fetch_bodacc_records(siren)
        if raw:
            return records
        return [_bodacc_row(record, siren) for record in records]

    def _datagouv_url(self) -> str:
        return str(
            self._get_config_or_env(
                "DATAGOUV_URL",
                default=self.config_defaults["DATAGOUV_URL"],
            )
        ).rstrip("/")

    def _bodacc_api_url(self) -> str:
        payload = self._call_api(f"{self._datagouv_url()}/api/1/dataservices/{_BODACC_DATASERVICE}")
        base_url = payload.get("base_api_url")
        if not isinstance(base_url, str) or not base_url.strip():
            raise ValueError("data.gouv.fr BODACC dataservice has no base API URL")
        return base_url.rstrip("/")

    def _fetch_bodacc_records(self, siren: str) -> list[dict[str, Any]]:
        url = f"{self._bodacc_api_url()}/catalog/datasets/annonces-commerciales/records"
        records: list[dict[str, Any]] = []
        offset = 0
        while True:
            params: dict[str, str | int] = {
                "where": f'registre="{siren}"',
                "limit": _PAGE_SIZE,
                "offset": offset,
                "order_by": "dateparution desc",
                "lang": "fr",
                "timezone": "Europe/Paris",
            }
            response = requests.get(url, params=params, timeout=10)
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                break
            page = payload.get("records") or []
            for item in page:
                fields = _record_fields(item)
                if fields:
                    records.append(fields)
            offset += len(page)
            total = payload.get("total_count")
            if not page or (isinstance(total, int) and offset >= total):
                break
        return records


def _record_fields(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    record = item.get("record")
    if isinstance(record, dict) and isinstance(record.get("fields"), dict):
        return record["fields"]
    if isinstance(item.get("fields"), dict):
        return item["fields"]
    return item


def _bodacc_row(record: dict[str, Any], siren: str) -> dict[str, Any]:
    jugement = _json_dict(record.get("jugement"))
    depot = _json_dict(record.get("depot"))
    acte = _json_dict(record.get("acte"))
    modification = _json_dict(record.get("modificationsgenerales"))
    radiation = _json_dict(record.get("radiationaurcs"))
    published = text(record.get("dateparution"))
    title = (
        text(jugement.get("nature"))
        or text(record.get("familleavis_lib"))
        or text(record.get("commercant"))
        or "bodacc"
    )
    description = (
        text(jugement.get("complementJugement"))
        or text(modification.get("descriptif"))
        or text(acte.get("descriptif"))
        or text(depot.get("typeDepot"))
        or text(radiation.get("descriptif"))
        or text(record.get("familleavis_lib"))
    )
    file_url, filename = bodacc_pdf(record)
    metadata = dict(record)
    metadata["publication"] = "bodacc"
    return {
        "event_type": text(record.get("familleavis")) or "bodacc",
        "document_type": "bodacc",
        "title": title,
        "date": _bodacc_event_date(jugement, depot, acte, radiation, published),
        "valid_from": published,
        "description": resume(description),
        "reference": text(record.get("id")),
        "siren": siren,
        "url": text(record.get("url_complete")),
        "filename": filename,
        "file_url": file_url,
        "metadata": metadata,
    }


def _json_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    raw = text(value)
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _bodacc_date(value: Any) -> str | None:
    raw = text(value)
    if not raw:
        return None
    iso = re.match(r"^(\d{4}-\d{2}-\d{2})", raw)
    if iso:
        return iso.group(1)
    match = re.match(
        r"^(\d{1,2})\s+([A-Za-zéûô]+)\s+(\d{4})$",
        raw,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    month = _FRENCH_MONTHS.get(match.group(2).lower())
    if not month:
        return None
    return f"{match.group(3)}-{month:02d}-{int(match.group(1)):02d}"


def _bodacc_event_date(
    jugement: dict[str, Any],
    depot: dict[str, Any],
    acte: dict[str, Any],
    radiation: dict[str, Any],
    published: str | None,
) -> str | None:
    judgment_date = _bodacc_date(jugement.get("date"))
    if judgment_date:
        return judgment_date
    closing = _bodacc_date(depot.get("dateCloture"))
    if closing:
        return closing
    acte_date = _bodacc_date(acte.get("dateCommencementActivite") or acte.get("dateImmatriculation"))
    if acte_date:
        return acte_date
    radiation_date = _bodacc_date(radiation.get("dateRadiation") or radiation.get("date"))
    if radiation_date:
        return radiation_date
    return published
