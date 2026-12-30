import json
import re
from typing import Any

import requests

from . import OrganizationAtlasFranceProvider, resume, text
from ._bodacc import bodacc_pdf

_PAGE_SIZE = 100
_PDF_BASE = "https://www.journal-officiel.gouv.fr/telechargements/BALO/pdf/"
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


class DilaopendataProvider(OrganizationAtlasFranceProvider):
    name = "dilaopendata"
    display_name = "DILA OpenData"
    description = "DILA open data BALO catalogue and BODACC flux"
    required_packages = ["requests"]
    document_type = "balo"
    config_keys = ["BASE_URL", "BODACC_BASE_URL"]
    config_defaults = {
        "BASE_URL": "https://journal-officiel-datadila.opendatasoft.com",
        "BODACC_BASE_URL": "https://bodacc-datadila.opendatasoft.com",
    }
    documentation_url = "https://journal-officiel-datadila.opendatasoft.com/explore/dataset/balo/api/"
    site_url = "https://journal-officiel-datadila.opendatasoft.com"
    status_url = None
    priority = 7

    def _base_url(self) -> str:
        return str(self._get_config_or_env("BASE_URL", default=self.config_defaults["BASE_URL"])).rstrip("/")

    def _bodacc_base_url(self) -> str:
        return str(
            self._get_config_or_env(
                "BODACC_BASE_URL",
                default=self.config_defaults["BODACC_BASE_URL"],
            )
        ).rstrip("/")

    def get_regulated_financial_publications(self, code: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        siren = self._siren_from_code(code)
        if not siren:
            return []
        records = _opendatasoft_records(
            f"{self._base_url()}/api/explore/v2.1/catalog/datasets/balo/records",
            f'siren="{siren}"',
        )
        if raw:
            return records
        return [_balo_row(record, siren, self.document_type) for record in records]

    def get_legal_publications(self, code: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        siren = self._siren_from_code(code)
        if not siren:
            return []
        records = _opendatasoft_records(
            f"{self._bodacc_base_url()}/api/explore/v2.1/catalog/datasets/annonces-commerciales/records",
            f'registre="{siren}"',
        )
        if raw:
            return records
        return [_bodacc_row(record, siren) for record in records]


def _opendatasoft_records(url: str, where: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    offset = 0
    while True:
        params: dict[str, str | int] = {
            "where": where,
            "limit": _PAGE_SIZE,
            "offset": offset,
            "order_by": "dateparution desc",
            "lang": "fr",
            "timezone": "Europe/Paris",
        }
        response = requests.get(
            url,
            params=params,
            timeout=10,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            break
        page = payload.get("results") or []
        records.extend(item for item in page if isinstance(item, dict))
        offset += len(page)
        total = payload.get("total_count")
        if not page or (isinstance(total, int) and offset >= total):
            break
    return records


def _balo_row(record: dict[str, Any], siren: str, document_type: str) -> dict[str, Any]:
    filename = text(record.get("fichiers_joints_fichier_pdf_text"))
    published = text(record.get("parutiondate")) or _compact_date(record.get("dateparution"))
    publication_date = text(record.get("dateparution"))
    label = text(record.get("facette_categorie_libelle"))
    title = label.replace("##", " - ") if label else document_type
    return {
        "document_type": document_type,
        "title": title,
        "date": publication_date,
        "valid_from": publication_date,
        "resume": resume(record.get("ftcontent")),
        "reference": text(record.get("id_annonce")),
        "siren": siren,
        "filename": filename,
        "file_url": _pdf_url(published, filename),
        "metadata": {
            "publication": document_type,
            "announce": text(record.get("categorie_code")),
            "case": text(record.get("numero_affaire")),
            "bulletin": text(record.get("num_bulletin")),
            "filename": filename,
        },
    }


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


def _compact_date(value: Any) -> str | None:
    raw = text(value)
    if not raw:
        return None
    digits = re.sub(r"\D", "", raw)
    return digits[:8] if len(digits) >= 8 else None


def _pdf_url(published: str | None, filename: str | None) -> str | None:
    if not published or not filename or len(published) < 8:
        return None
    return f"{_PDF_BASE}{published[:4]}/{published[4:8]}/{filename}"
