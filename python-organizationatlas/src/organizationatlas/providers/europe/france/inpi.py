import json
import logging
import time
from base64 import urlsafe_b64decode
from collections.abc import Mapping
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http import HTTPStatus
from typing import Any, cast

import requests
from providerkit.kit.auth import drop_auth, remember_auth
from providerkit.kit.retry import RateLimitError, retry_after_seconds

from organizationatlas.providers import remember_reference_lookup

from . import OrganizationAtlasFranceProvider

logger = logging.getLogger(__name__)

# INPI answers 429 when login is repeated. The shared auth cache keeps one
# state for every provider instance until shortly before it expires.
_TOKEN_FALLBACK_SECONDS = 50 * 60
_TOKEN_MARGIN_SECONDS = 60


class InpiProvider(OrganizationAtlasFranceProvider):
    name = "inpi"
    display_name = "INPI"
    description = "Institut National de la Propriété Industrielle - Registre national des entreprises"
    required_packages = ["requests"]
    config_keys = ["API_USERNAME", "API_PASSWORD", "BASE_URL", "SSO_URL"]
    config_defaults = {
        "BASE_URL": "https://registre-national-entreprises.inpi.fr",
        "SSO_URL": "https://registre-national-entreprises.inpi.fr/api/sso/login",
    }
    documentation_url = "https://www.inpi.fr/fr/services-et-outils/api"
    site_url = "https://www.inpi.fr"
    status_url = None
    priority = 5

    _address_prefixes = (
        "content.personneMorale.adresseEntreprise.adresse",
        "content.personneMorale.etablissementPrincipal.adresse",
        "content.personnePhysique.etablissementPrincipal.adresse",
        "content.personnePhysique.adresseEntreprise.adresse",
        # Legacy RNE wrapper (pre-2023 payloads)
        "formality.content.personneMorale.adresseEntreprise.adresse",
        "formality.content.personneMorale.etablissementPrincipal.adresse",
        "formality.content.personnePhysique.etablissementPrincipal.adresse",
        "formality.content.personnePhysique.adresseEntreprise.adresse",
    )

    fields_associations = {
        "reference": (
            "content.personneMorale.etablissementPrincipal.descriptionEtablissement.siret",
            "siren",
            "formality.siren",
            "content.personneMorale.identite.entreprise.siren",
            "formality.content.personneMorale.etablissementPrincipal.descriptionEtablissement.siret",
            "formality.content.personneMorale.identite.entreprise.siren",
        ),
        "siren": (
            "siren",
            "formality.siren",
            "content.personneMorale.identite.entreprise.siren",
            "formality.content.personneMorale.identite.entreprise.siren",
        ),
        "siret": (
            "content.personneMorale.etablissementPrincipal.descriptionEtablissement.siret",
            "formality.content.personneMorale.etablissementPrincipal.descriptionEtablissement.siret",
            "content.personnePhysique.etablissementPrincipal.descriptionEtablissement.siret",
            "formality.content.personnePhysique.etablissementPrincipal.descriptionEtablissement.siret",
        ),
        "ape": (
            "content.personneMorale.identite.entreprise.codeApe",
            "content.personneMorale.etablissementPrincipal.descriptionEtablissement.codeApe",
            "content.personnePhysique.etablissementPrincipal.descriptionEtablissement.codeApe",
            "formality.content.personneMorale.identite.entreprise.codeApe",
            "formality.content.personneMorale.etablissementPrincipal.descriptionEtablissement.codeApe",
            "formality.content.personnePhysique.etablissementPrincipal.descriptionEtablissement.codeApe",
        ),
        "legalform": (
            "content.personneMorale.identite.entreprise.formeJuridique",
            "content.natureCreation.formeJuridique",
            "formality.content.personneMorale.identite.entreprise.formeJuridique",
            "formality.content.natureCreation.formeJuridique",
            "formality.formeJuridique",
            "formeJuridique",
        ),
        "since": (
            "content.natureCreation.dateCreation",
            "formality.content.natureCreation.dateCreation",
            "content.registreAnterieur.rncs.dateImmatriculation",
            "formality.content.registreAnterieur.rncs.dateImmatriculation",
        ),
        "registry_type": (
            "content.registreAnterieur.rncs.estPresent",
            "formality.content.registreAnterieur.rncs.estPresent",
        ),
        "registry_authority": (
            "content.personneMorale.observations.rcs.rcs.nomGreffe",
            "formality.content.personneMorale.observations.rcs.rcs.nomGreffe",
            "content.personnePhysique.observations.rcs.rcs.nomGreffe",
            "formality.content.personnePhysique.observations.rcs.rcs.nomGreffe",
            "greffe.nom",
            "nomGreffe",
        ),
        "denomination": (
            "content.personneMorale.identite.entreprise.denomination",
            "content.personnePhysique.identite.entreprise.denomination",
            "content.personneMorale.identite.description.sigle",
            "content.personnePhysique.etablissementPrincipal.descriptionEtablissement.nomCommercial",
            "content.personneMorale.etablissementPrincipal.descriptionEtablissement.nomCommercial",
            "companyName",
            "formality.content.personneMorale.identite.entreprise.denomination",
            "formality.content.personnePhysique.identite.entreprise.denomination",
        ),
    }

    def __init__(self, **kwargs: Any):
        super().__init__(**kwargs)
        self._token: str | None = None

    def _get_token(self) -> str:
        if self._token:
            return self._token
        token = remember_auth(self._token_cache_key(), self._load_token)
        self._token = str(token)
        return self._token

    def _load_token(self) -> tuple[str, float]:
        token, ttl = self._request_token()
        return token, ttl if ttl > 0 else 0

    def _request_token(self) -> tuple[str, float]:
        username = self._get_config_or_env("API_USERNAME")
        password = self._get_config_or_env("API_PASSWORD")
        if not username or not password:
            raise ValueError("INPI API_USERNAME and API_PASSWORD are required")
        response = requests.post(
            self._get_config_or_env("SSO_URL"),
            json={"username": username, "password": password},
            headers={"Content-Type": "application/json"},
            timeout=10,
        )
        self._raise_for_status(response)
        data = response.json()
        token = data.get("token") or data.get("access_token")
        if not token:
            raise ValueError("INPI authentication response does not contain a token")
        return str(token), _token_ttl(str(token), data)

    def _token_cache_key(self) -> str:
        username = self._get_config_or_env("API_USERNAME") or ""
        url = self._get_config_or_env("SSO_URL") or ""
        return f"inpi|{username}|{url}"

    def _drop_token(self) -> None:
        rejected = self._token
        self._token = None
        drop_auth(self._token_cache_key(), rejected)

    def _call_api(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any] | list[dict[str, Any]] | None:
        token = self._get_token()
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        response = requests.get(url, headers=headers, params=params, timeout=10)
        if response.status_code == HTTPStatus.UNAUTHORIZED:
            self._drop_token()
            token = self._get_token()
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
            }
            response = requests.get(url, headers=headers, params=params, timeout=10)
        if response.status_code == HTTPStatus.NOT_FOUND:
            return None
        self._raise_for_status(response)
        return cast("dict[str, Any] | list[dict[str, Any]]", response.json())

    def _content_root(self, data: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(data, dict):
            return None
        content = data.get("content")
        if isinstance(content, dict):
            return content
        return self._get_nested_value(data, "formality.content")

    def _principal_establishment(self, data: dict[str, Any]) -> dict[str, Any] | None:
        content = self._content_root(data)
        if not content:
            return None
        for person_key in ("personneMorale", "personnePhysique"):
            person = content.get(person_key)
            if not isinstance(person, dict):
                continue
            principal = principal_from_person(person)
            if principal:
                return principal
        return None

    def normalize(
        self,
        data: dict[str, Any],
        config: dict[str, Any] | None = None,
        raw: bool = True,
    ) -> dict[str, Any]:
        if not isinstance(data, dict):
            return {}
        return super().normalize(data, config, raw)

    def get_normalize_reference(self, data: dict[str, Any]) -> str | None:
        # Document rows already carry their own identifier. The organization mapping
        # would otherwise replace it with the SIREN.
        if not isinstance(data, dict):
            return None
        reference = data.get("reference")
        if reference in (None, ""):
            reference = self._fr_value(data, "reference")
        if reference in (None, ""):
            return None
        return str(reference)

    def get_normalize_denomination(self, data: dict[str, Any]) -> str | None:
        denomination = self._get_nested_value(data, self.fields_associations["denomination"])
        if denomination:
            return str(denomination)

        establishment = self._principal_establishment(data)
        commercial_name = trade_name(establishment)
        if commercial_name:
            return commercial_name

        return denomination_from_entrepreneur(data, self._get_nested_value)

    def _address_record(self, data: dict[str, Any]) -> dict[str, Any] | None:
        establishment = self._principal_establishment(data)
        if establishment:
            addr = usable_address(establishment.get("adresse"))
            if addr:
                return addr
        for prefix in self._address_prefixes:
            addr = usable_address(self._get_nested_value(data, prefix))
            if addr:
                return addr
        return None

    def get_normalize_is_headquarters(self, data: dict[str, Any]) -> bool:
        establishment = self._marked_principal(data)
        if not establishment:
            return False
        return usable_address(establishment.get("adresse")) is not None

    def _marked_principal(self, data: dict[str, Any]) -> dict[str, Any] | None:
        content = self._content_root(data)
        if not content:
            return None
        for person_key in ("personneMorale", "personnePhysique"):
            found = self._person_principal(content.get(person_key))
            if found:
                return found
        return None

    def _person_principal(self, person: Any) -> dict[str, Any] | None:
        if not isinstance(person, dict):
            return None
        principal = person.get("etablissementPrincipal")
        if isinstance(principal, dict) and usable_address(principal.get("adresse")) is not None:
            return principal
        for key in ("autresEtablissements", "etablissements"):
            establishments = person.get(key)
            if not isinstance(establishments, list):
                continue
            for establishment in establishments:
                if not isinstance(establishment, dict):
                    continue
                description = establishment.get("descriptionEtablissement") or {}
                if not description.get("indicateurEtablissementPrincipal"):
                    continue
                if usable_address(establishment.get("adresse")) is not None:
                    return establishment
        return None

    def get_normalize_address_json(self, data: dict[str, Any]) -> dict[str, Any] | None:
        if _is_person_row(data):
            payload = data.get("address_json")
            return payload if isinstance(payload, dict) else None
        addr = self._address_record(data)
        if not addr:
            return None
        return filled_address(address_payload(addr, self.geo_code, self.geo_country))

    def get_normalize_address(self, data: dict[str, Any]) -> str | None:
        if _is_person_row(data):
            return data.get("address") or address_text(self.get_normalize_address_json(data))
        return address_text(self.get_normalize_address_json(data))

    def get_normalize_description(self, data: dict[str, Any]) -> str | None:
        return description_text(data, self._get_nested_value)

    def get_normalize_registry_type(self, data: dict[str, Any]) -> str | None:
        present = self._get_nested_value(
            data,
            self.fields_associations["registry_type"],
        )
        if present is True or (isinstance(present, str) and present.strip().lower() == "true"):
            return "RNCS"
        return None

    @staticmethod
    def _warn_if_rate_limited(response: requests.Response) -> None:
        if response.status_code != HTTPStatus.TOO_MANY_REQUESTS:
            return
        logger.warning(_rate_limit_message(response))

    def _raise_for_status(self, response: requests.Response) -> None:
        self._warn_if_rate_limited(response)
        if response.status_code == HTTPStatus.TOO_MANY_REQUESTS:
            raise RateLimitError(
                _rate_limit_message(response),
                retry_after=retry_after_seconds(response),
            )
        response.raise_for_status()

    def _companies_api_url(self) -> str:
        return f"{self._get_config_or_env('BASE_URL')}/api/companies"

    def _siren_from_code(self, code: str) -> str | None:
        if self.is_siren(code):
            return self._format_siren(code)
        if self.is_siret(code):
            return self._format_siret(code)[:9]
        return None

    def _extract_companies(self, result: dict[str, Any] | list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        if not result:
            return []
        if isinstance(result, list):
            return [item for item in result if isinstance(item, dict)]
        if isinstance(result, dict):
            for key in ("companies", "organizations", "data"):
                items = result.get(key)
                if isinstance(items, list):
                    return [item for item in items if isinstance(item, dict)]
            if any(result.get(key) for key in ("siren", "formality", "content", "companyName")):
                return [result]
        return []

    def search_organization(self, query: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        if not query:
            return []
        if self.is_siren(query) or self.is_siret(query):
            detail = self.search_organization_by_reference(query, raw=raw, **kwargs)
            return [detail] if detail else []
        result = self._call_api(
            self._companies_api_url(),
            params={"companyName": query, "page": 1, "pageSize": 20},
        )
        return self._extract_companies(result)

    def get_legal_documents(self, code: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        return self._attachment_rows(code, "actes", raw)

    def get_accounting_documents(self, code: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        return self._attachment_rows(code, "bilans", raw)

    def get_administrative_data(self, code: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        record = self.search_organization_by_reference(code, raw=True)
        if not record:
            return []
        if raw:
            return [record]
        return [_administrative_row(record, self)]

    def get_organization_officers(self, code: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        record = self.search_organization_by_reference(code, raw=True)
        if not isinstance(record, dict):
            return []
        powers = _pouvoirs(record)
        if raw:
            return powers
        siren = self._siren_from_code(code) or str(record.get("siren") or "")
        starts = _mandate_starts(record)
        return [_officer_row(power, siren, starts, self.geo_code, self.geo_country) for power in powers]

    def get_ultimate_beneficial_owners(self, code: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        record = self.search_organization_by_reference(code, raw=True)
        if not isinstance(record, dict):
            return []
        owners = _beneficial_owners(record)
        if raw:
            return owners
        siren = self._siren_from_code(code) or str(record.get("siren") or "")
        return [_beneficial_owner_row(owner, siren, self.geo_code, self.geo_country) for owner in owners]

    def download_file(self, url: str) -> bytes | None:
        base = str(self._get_config_or_env("BASE_URL")).rstrip("/")
        if not url.startswith(f"{base}/"):
            return None
        token = self._get_token()
        response = requests.get(
            url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=30,
        )
        if response.status_code == HTTPStatus.UNAUTHORIZED:
            self._drop_token()
            token = self._get_token()
            response = requests.get(
                url,
                headers={"Authorization": f"Bearer {token}"},
                timeout=30,
            )
        self._warn_if_rate_limited(response)
        if not response.ok:
            return None
        return response.content

    def _attachment_rows(self, code: str, key: str, raw: bool) -> list[dict[str, Any]]:
        siren = self._siren_from_code(code)
        if not siren:
            return []
        payload = self._call_api(f"{self._companies_api_url()}/{siren}/attachments")
        records = payload.get(key) if isinstance(payload, dict) else None
        rows = [record for record in records or [] if isinstance(record, dict) and not record.get("deleted")]
        if raw:
            return rows
        mapper = _acte_row if key == "actes" else _bilan_row
        return [mapper(record, siren, self._base_url()) for record in rows]

    def _base_url(self) -> str:
        return str(self._get_config_or_env("BASE_URL")).rstrip("/")

    @remember_reference_lookup
    def search_organization_by_reference(self, code: str, raw: bool = False, **kwargs: Any) -> dict[str, Any] | None:
        siren = self._siren_from_code(code)
        if not siren:
            return None
        companies = self._extract_companies(
            self._call_api(
                self._companies_api_url(),
                params={"page": 1, "pageSize": 1, "siren[]": siren},
            )
        )
        if companies:
            return companies[0]
        companies = self._extract_companies(self._call_api(f"{self._companies_api_url()}/{siren}"))
        return companies[0] if companies else None


_ENTREPRENEUR_PREFIXES = (
    "content.personnePhysique.identite.entrepreneur",
    "formality.content.personnePhysique.identite.entrepreneur",
)
_ACTIVITY_PATHS = (
    "content.personneMorale.identite.entreprise.activitePrincipale",
    "content.personnePhysique.identite.entreprise.activitePrincipale",
    "formality.content.personneMorale.identite.entreprise.activitePrincipale",
    "formality.content.personnePhysique.identite.entreprise.activitePrincipale",
)
_LEGAL_NATURE_PATHS = (
    "content.personneMorale.identite.entreprise.natureJuridique",
    "content.personnePhysique.identite.entreprise.natureJuridique",
    "formality.content.personneMorale.identite.entreprise.natureJuridique",
    "formality.content.personnePhysique.identite.entreprise.natureJuridique",
)
_ADDRESS_KEYS = ("voie", "numVoie", "codePostal", "commune", "complementLocalisation")
_ADDRESS_LINE_KEYS = ("address_line1", "postal_code", "city")


def principal_from_establishments(establishments: Any) -> dict[str, Any] | None:
    if not isinstance(establishments, list):
        return None
    for establishment in establishments:
        if not isinstance(establishment, dict):
            continue
        description = establishment.get("descriptionEtablissement") or {}
        if description.get("indicateurEtablissementPrincipal"):
            return establishment
    if establishments and isinstance(establishments[0], dict):
        return establishments[0]
    return None


def principal_from_person(person: dict[str, Any]) -> dict[str, Any] | None:
    principal = person.get("etablissementPrincipal")
    if isinstance(principal, dict):
        return principal
    for key in ("autresEtablissements", "etablissements"):
        principal = principal_from_establishments(person.get(key))
        if principal:
            return principal
    return None


def person_name_from_description(description: dict[str, Any] | None) -> str | None:
    if not isinstance(description, dict):
        return None
    prenoms = description.get("prenoms") or []
    if isinstance(prenoms, str):
        prenoms = [prenoms]
    first = " ".join(str(part) for part in prenoms if part)
    last = description.get("nomUsage") or description.get("nom")
    parts = [part for part in (first, last) if part]
    return " ".join(parts) if parts else None


def _name_from_entrepreneur(entrepreneur: dict[str, Any]) -> str | None:
    name = person_name_from_description(entrepreneur.get("descriptionPersonne"))
    if name:
        return name
    conjoint = entrepreneur.get("conjoint")
    if isinstance(conjoint, dict):
        return person_name_from_description(conjoint.get("descriptionPersonne"))
    return None


def denomination_from_entrepreneur(data: dict[str, Any], get_nested) -> str | None:
    for prefix in _ENTREPRENEUR_PREFIXES:
        entrepreneur = get_nested(data, prefix)
        if not isinstance(entrepreneur, dict):
            continue
        name = _name_from_entrepreneur(entrepreneur)
        if name:
            return name
    return None


def trade_name(establishment: dict[str, Any] | None) -> str | None:
    if not establishment:
        return None
    description = establishment.get("descriptionEtablissement") or {}
    for key in ("nomCommercial", "enseigne", "nomExploitation"):
        value = description.get(key)
        if value:
            return str(value)
    return None


def usable_address(addr: Any) -> dict[str, Any] | None:
    if not isinstance(addr, dict):
        return None
    if any(addr.get(key) for key in _ADDRESS_KEYS):
        return addr
    return None


def _street_has_number(voie: str, numero: str) -> bool:
    return bool(voie and numero and (voie == numero or voie.startswith(f"{numero} ")))


def street_line(addr: dict[str, Any]) -> str | None:
    """Build the street line without repeating a number already present in ``voie``.

    INPI sometimes returns ``voie`` as the full line (``295 Boulevard Saint-Denis``)
    while ``numVoie`` and ``typeVoie`` are also set.
    """
    numero = str(addr.get("numVoie") or "").strip()
    repetition = str(addr.get("indiceRepetition") or "").strip()
    type_voie = str(addr.get("typeVoie") or "").strip()
    voie = str(addr.get("voie") or "").strip()
    if _street_has_number(voie, numero):
        return _numbered_street(voie, numero, repetition)
    parts = [part for part in (numero, repetition, type_voie, voie) if part]
    return " ".join(parts) or None


def _numbered_street(voie: str, numero: str, repetition: str) -> str:
    if repetition and f" {repetition} " not in f" {voie} ":
        return f"{numero} {repetition}{voie[len(numero) :]}"
    return voie


def country_code(code: Any, geo_code: str) -> str:
    value = str(code or "").strip().upper()
    if value in {"FRA", "FRANCE", ""}:
        return geo_code
    return value[:2]


def address_payload(addr: dict[str, Any], geo_code: str, geo_country: str) -> dict[str, Any]:
    payload = {
        "address_line1": street_line(addr),
        "number": str(addr.get("indiceRepetition") or "").strip() or None,
        "address_line2": str(addr.get("complementLocalisation") or "").strip() or None,
        "postal_code": addr.get("codePostal") or None,
        "city": addr.get("commune") or None,
        "country": addr.get("pays") or geo_country,
        "country_code": country_code(addr.get("codePays"), geo_code),
    }
    return {key: value for key, value in payload.items() if value not in (None, "")}


def filled_address(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    if not payload:
        return None
    if not any(payload.get(key) for key in _ADDRESS_LINE_KEYS):
        return None
    return payload


def address_text(payload: dict[str, Any] | None) -> str | None:
    if not payload:
        return None
    parts = [
        payload.get("address_line1"),
        payload.get("address_line2"),
        payload.get("postal_code"),
        payload.get("city"),
    ]
    text_parts = [str(part) for part in parts if part]
    return ", ".join(text_parts) if text_parts else None


def _acte_row(record: dict[str, Any], siren: str, base_url: str) -> dict[str, Any]:
    deposited = _day(record.get("dateDepot"))
    identifier = str(record.get("id") or "")
    return {
        "document_type": "legal_document",
        "title": _acte_title(record),
        "date": deposited,
        "valid_from": deposited,
        "resume": _acte_resume(record),
        "reference": identifier,
        "siren": siren,
        "filename": _filename(record.get("nomDocument"), identifier),
        "file_url": _download_url(base_url, "actes", identifier, record),
        "metadata": _sourced(record, "acte"),
    }


def _bilan_row(record: dict[str, Any], siren: str, base_url: str) -> dict[str, Any]:
    closed = _day(record.get("dateCloture"))
    deposited = _day(record.get("dateDepot"))
    identifier = str(record.get("id") or "")
    kind = str(record.get("typeBilan") or "").strip()
    title = "Annual accounts"
    if closed:
        title = f"{title} {closed}"
    elif kind:
        title = f"{title} {kind}"
    return {
        "document_type": "accounting_document",
        "title": title,
        "date": closed or deposited,
        "valid_from": deposited,
        "resume": kind or None,
        "reference": identifier,
        "siren": siren,
        "filename": _filename(record.get("nomDocument"), identifier),
        "file_url": _download_url(base_url, "bilans", identifier, record),
        "metadata": _sourced(record, "bilan"),
    }


def _administrative_row(record: dict[str, Any], provider: InpiProvider) -> dict[str, Any]:
    siren = provider._siren_from_code(str(record.get("siren") or "")) or str(record.get("siren") or "")
    return {
        "title": provider.get_normalize_denomination(record) or siren,
        "date": provider.get_normalize_since(record),
        "valid_from": None,
        "description": provider.get_normalize_address(record),
        "reference": siren,
        "siren": siren,
        "metadata": _sourced(record, "entreprise"),
    }


def _sourced(record: dict[str, Any], kind: str) -> dict[str, Any]:
    metadata = dict(record)
    metadata["kind"] = kind
    return metadata


def _acte_title(record: dict[str, Any]) -> str:
    labels = []
    for item in record.get("typeRdd") or []:
        if isinstance(item, dict) and item.get("typeActe"):
            labels.append(str(item["typeActe"]).strip())
    if labels:
        return " - ".join(label for label in labels if label)
    return str(record.get("libelle") or record.get("nomDocument") or "Legal document")


def _acte_resume(record: dict[str, Any]) -> str | None:
    decisions = []
    for item in record.get("typeRdd") or []:
        if isinstance(item, dict) and item.get("decision"):
            decisions.append(str(item["decision"]).strip())
    cleaned = [item for item in decisions if item]
    return "; ".join(cleaned) or None


def _download_url(base_url: str, collection: str, identifier: str, record: dict[str, Any]) -> str | None:
    if not identifier or not _is_public(record):
        return None
    return f"{base_url}/api/{collection}/{identifier}/download"


def _is_public(record: dict[str, Any]) -> bool:
    confidentiality = str(record.get("confidentiality") or "Public").strip().lower()
    return confidentiality in {"", "public"}


def _filename(name: Any, identifier: str) -> str:
    filename = str(name or identifier or "document").strip() or "document"
    if not filename.lower().endswith(".pdf"):
        filename = f"{filename}.pdf"
    return filename


def _rate_limit_message(response: requests.Response) -> str:
    wait = _retry_after_seconds(response)
    if wait is None:
        detail = _rate_limit_detail(response)
        if detail:
            return f"INPI rate limit reached (HTTP 429). {detail}"
        return "INPI rate limit reached (HTTP 429). This address is temporarily blocked."
    return f"INPI rate limit reached (HTTP 429). Retry in {_format_wait(wait)}."


def _retry_after_seconds(response: requests.Response) -> int | None:
    header = _header(response, "Retry-After")
    if header.isdigit():
        return int(header)
    if header:
        try:
            moment = parsedate_to_datetime(header)
        except (TypeError, ValueError, IndexError, OverflowError):
            moment = None
        if moment is not None:
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            return max(0, int((moment - datetime.now(timezone.utc)).total_seconds()))
    payload = _json_body(response)
    for key in ("retry_after", "retryAfter", "delay"):
        value = payload.get(key) if isinstance(payload, dict) else None
        if isinstance(value, (int, float)) and value >= 0:
            return int(value)
        if isinstance(value, str) and value.strip().isdigit():
            return int(value.strip())
    reset = _header(response, "X-RateLimit-Reset")
    if reset.isdigit():
        return max(0, int(reset) - int(time.time()))
    return None


def _rate_limit_detail(response: requests.Response) -> str:
    payload = _json_body(response)
    if isinstance(payload, dict):
        for key in ("message", "error", "detail"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    text = getattr(response, "text", "")
    if isinstance(text, str):
        cleaned = " ".join(text.split())
        if cleaned and not cleaned.startswith("{") and not cleaned.startswith("<"):
            return cleaned[:240]
    return ""


def _json_body(response: requests.Response) -> Any:
    content_type = _header(response, "Content-Type")
    if content_type and "json" not in content_type.lower():
        return None
    try:
        return response.json()
    except (ValueError, AttributeError):
        return None


def _header(response: requests.Response, name: str) -> str:
    headers = getattr(response, "headers", None)
    if not isinstance(headers, Mapping):
        return ""
    value = headers.get(name)
    if value in (None, ""):
        value = headers.get(name.lower())
    return str(value).strip() if value not in (None, "") else ""


def _format_wait(seconds: int) -> str:
    seconds = max(0, seconds)
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    parts = []
    if hours:
        parts.append(f"{hours} hour" if hours == 1 else f"{hours} hours")
    if minutes:
        parts.append(f"{minutes} minute" if minutes == 1 else f"{minutes} minutes")
    if secs or not parts:
        parts.append(f"{secs} second" if secs == 1 else f"{secs} seconds")
    return " ".join(parts)


def _token_ttl(token: str, payload: dict[str, Any]) -> float:
    expires_in = payload.get("expires_in") or payload.get("expiresIn")
    if isinstance(expires_in, (int, float)) and expires_in > _TOKEN_MARGIN_SECONDS:
        return float(expires_in) - _TOKEN_MARGIN_SECONDS
    expiry = _jwt_expiry(token)
    if expiry is None:
        return _TOKEN_FALLBACK_SECONDS
    remaining = expiry - time.time() - _TOKEN_MARGIN_SECONDS
    return remaining if remaining > 0 else 0


def _jwt_expiry(token: str) -> float | None:
    parts = token.split(".")
    if len(parts) < 2:
        return None
    padded = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        data = json.loads(urlsafe_b64decode(padded))
    except (ValueError, json.JSONDecodeError):
        return None
    expiry = data.get("exp") if isinstance(data, dict) else None
    if isinstance(expiry, (int, float)):
        return float(expiry)
    return None


def _day(value: Any) -> str | None:
    text = str(value or "").strip()
    return text[:10] if len(text) >= 10 else None


def _iso_day(text: str) -> str | None:
    if len(text) >= 10 and text[4] == "-" and text[7] == "-" and text[:4].isdigit() and text[5:7].isdigit():
        return text[:10]
    return None


def _iso_month(text: str) -> str | None:
    if len(text) >= 7 and text[4] == "-" and text[:4].isdigit() and text[5:7].isdigit():
        return f"{text[:7]}-01"
    return None


def _iso_year(text: str) -> str | None:
    if len(text) >= 4 and text[:4].isdigit() and (len(text) == 4 or not text[4].isdigit()):
        return f"{text[:4]}-01-01"
    return None


def _birth_text(value: Any) -> str | None:
    text = str(value or "").strip()
    return _iso_day(text) or _iso_month(text) or _iso_year(text)


_POUVOIR_PATHS = (
    "content.personneMorale.composition.pouvoirs",
    "formality.content.personneMorale.composition.pouvoirs",
    "content.personnePhysique.composition.pouvoirs",
    "formality.content.personnePhysique.composition.pouvoirs",
)
_BENEFICIAL_OWNER_PATHS = (
    "content.personneMorale.beneficiairesEffectifs",
    "formality.content.personneMorale.beneficiairesEffectifs",
    "content.personnePhysique.beneficiairesEffectifs",
    "formality.content.personnePhysique.beneficiairesEffectifs",
)
_ROLE_LABELS = {
    "11": "Membre",
    "13": "Contrôleur de gestion",
    "14": "Contrôleur des comptes",
    "23": "Autre associé majoritaire",
    "28": "Gérant et associé indéfiniment et solidairement responsable",
    "29": "Gérant et associé indéfiniment responsable",
    "30": "Gérant",
    "40": "Liquidateur",
    "41": "Associé unique",
    "51": "Président du conseil d'administration",
    "52": "Président du directoire",
    "53": "Directeur général",
    "55": "Dirigeant à l'étranger d'une personne morale étrangère",
    "56": "Dirigeant en France d'une personne morale étrangère",
    "60": "Président du conseil d'administration et directeur général",
    "61": "Président du conseil de surveillance",
    "63": "Membre du directoire",
    "64": "Membre du conseil de surveillance",
    "65": "Administrateur",
    "66": "Personne ayant le pouvoir d'engager à titre habituel la société",
    "67": "Personne ayant le pouvoir d'engager l'établissement",
    "69": "Directeur général unique de SA à directoire",
    "70": "Directeur général délégué",
    "71": "Commissaire aux comptes titulaire",
    "72": "Commissaire aux comptes suppléant",
    "73": "Président de SAS",
    "74": "Associé indéfiniment et solidairement responsable",
    "75": "Associé indéfiniment responsable",
    "76": "Représentant social d'une entreprise étrangère",
    "77": "Représentant fiscal d'une entreprise étrangère",
    "82": "Indivisaire",
    "86": "Exploitant pour le compte de l'indivision",
    "90": "Personne physique, exploitant en commun",
    "97": "Mandataire ad hoc",
    "98": "Administrateur provisoire",
    "99": "Autre",
    "100": "Repreneur",
    "101": "Entrepreneur",
    "103": "Suppléant",
    "104": "Personne chargée du contrôle",
    "105": "Personne décisionnaire désignée",
    "106": "Comptable",
    "107": "Héritier indivisaire",
    "108": "Loueur",
    "109": "Mandataire fiscal",
    "110": "Vice-président",
    "111": "Président",
    "120": "Président du conseil syndical",
    "121": "Président du conseil d'administration, directeur général et administrateur",
    "122": "Associé commandité",
    "130": "Associé commanditaire",
    "131": "Associé en nom",
    "140": "Président de l'EPIC",
    "150": "Avocat",
    "200": "Fiduciaire",
    "201": "Dirigeant",
    "203": "Membre bénéficiant d'un mandat général d'administration",
    "204": "Personne capable d'engager l'entité",
    "205": "Membre",
    "206": "Président",
    "207": "Directeur",
    "208": "Secrétaire général",
    "209": "Membre du conseil syndical",
    "210": "Président du conseil syndical",
    "211": "Trésorier",
    "212": "Secrétaire",
    "213": "Personne désignée par les statuts",
    "214": "Membre du conseil d'administration",
}


def _pouvoirs(record: dict[str, Any]) -> list[dict[str, Any]]:
    powers = _records_at(record, _POUVOIR_PATHS)
    if powers:
        return powers
    entrepreneur = _entrepreneur_power(record)
    return [entrepreneur] if entrepreneur else []


_MANDATE_EVENTS = frozenset({"30M", "34M", "35M"})


def _mandate_starts(record: dict[str, Any]) -> dict[str, str]:
    """Earliest mandate date found in the company history, keyed by representative id."""
    historique = _walk(record, "formality.historique")
    if not isinstance(historique, list):
        historique = record.get("historique") if isinstance(record.get("historique"), list) else []
    starts: dict[str, str] = {}
    for item in historique:
        if not isinstance(item, dict) or item.get("codeEvenement") not in _MANDATE_EVENTS:
            continue
        person_id = _history_power_id(str(item.get("cheminDateEffetId") or ""))
        started = _birth_text(item.get("dateEffet"))
        if not person_id or not started:
            continue
        previous = starts.get(person_id)
        if previous is None or started < previous:
            starts[person_id] = started
    return starts


def _history_power_id(path: str) -> str | None:
    marker = "pouvoirs["
    start = path.find(marker)
    if start < 0:
        return None
    start += len(marker)
    end = path.find("]", start)
    if end < 0:
        return None
    person_id = path[start:end]
    if not person_id or person_id.isdigit():
        return None
    return person_id


def _beneficial_owners(record: dict[str, Any]) -> list[dict[str, Any]]:
    return _records_at(record, _BENEFICIAL_OWNER_PATHS)


def _dict_field(payload: dict[str, Any], key: str) -> dict[str, Any]:
    value = payload.get(key)
    return value if isinstance(value, dict) else {}


def _officer_person(power: dict[str, Any]) -> dict[str, Any]:
    individual = _dict_field(power, "individu")
    representative = _dict_field(power, "representant")
    return _identity(individual) or _identity(representative) or _identity(power)


def _officer_start(power: dict[str, Any], starts: dict[str, str] | None) -> str:
    started = _birth_text(
        power.get("dateEffet") or power.get("dateDebut") or power.get("dateEffet34Or35M") or power.get("dateEffet31P")
    )
    return started or (starts or {}).get(str(power.get("representantId") or "")) or ""


def _officer_row(
    power: dict[str, Any],
    siren: str,
    starts: dict[str, str] | None = None,
    geo_code: str = "FR",
    geo_country: str = "france",
) -> dict[str, Any]:
    role_code, role = _role(power)
    company = _dict_field(power, "entreprise")
    person = _officer_person(power)
    first_name, last_name = _person_name(person)
    entity_name = str(company.get("denomination") or "").strip()
    name = f"{first_name} {last_name}".strip() or entity_name
    started = _officer_start(power, starts)
    ended = _birth_text(power.get("dateFin") or power.get("dateDesactivation"))
    return {
        "title": _titled(role, name),
        "role": role or None,
        "role_code": role_code or None,
        "first_name": first_name,
        "last_name": last_name,
        "entity_name": entity_name or None,
        "birth_date": _birth_text(person.get("dateDeNaissance")),
        "date": started,
        "valid_from": started,
        "valid_to": ended,
        "resume": role or None,
        "active": _is_active(power),
        "reference": _text(power.get("representantId") or power.get("id")),
        "siren": siren,
        "represented_siren": _text(company.get("siren")) or None,
        **_address_fields(_officer_address(power), geo_code, geo_country),
        "metadata": {**power, "kind": "pouvoir"},
    }


def _beneficial_owner_row(
    owner: dict[str, Any],
    siren: str,
    geo_code: str = "FR",
    geo_country: str = "france",
) -> dict[str, Any]:
    beneficiary = owner.get("beneficiaire") if isinstance(owner.get("beneficiaire"), dict) else owner
    person = _identity(beneficiary)
    first_name, last_name = _person_name(person)
    name = f"{first_name} {last_name}".strip()
    raw_terms = owner.get("modalite")
    terms = raw_terms if isinstance(raw_terms, dict) else {}
    percentage = terms.get("detentionPartTotale")
    voting = terms.get("detentionVoteTotal")
    started = _birth_text(owner.get("dateDebut") or owner.get("dateEffet"))
    ended = _birth_text(owner.get("dateFin") or owner.get("dateDesactivation"))
    return {
        "title": name or "Beneficial owner",
        "first_name": first_name,
        "last_name": last_name,
        "birth_date": _birth_text(person.get("dateDeNaissance")),
        "date": started,
        "valid_from": started,
        "valid_to": ended,
        "resume": _ownership_resume(percentage, voting),
        "active": _is_active(owner),
        "percentage": percentage,
        "voting_percentage": voting,
        "reference": _text(owner.get("beneficiaireId") or owner.get("id")),
        "siren": siren,
        **_address_fields(
            _owner_address(owner, beneficiary if isinstance(beneficiary, dict) else {}), geo_code, geo_country
        ),
        "metadata": {**owner, "kind": "beneficiaire"},
    }


def _officer_address(power: dict[str, Any]) -> dict[str, Any] | None:
    individual = _dict_field(power, "individu")
    representative = _dict_field(power, "representant")
    for node in (individual, representative, power):
        address = usable_address(node.get("adresseDomicile") or node.get("adresse"))
        if address:
            return address
    return usable_address(power.get("adresseEntreprise"))


def _owner_address(owner: dict[str, Any], beneficiary: dict[str, Any]) -> dict[str, Any] | None:
    for node in (beneficiary, owner):
        address = usable_address(node.get("adresseDomicile") or node.get("adresse"))
        if address:
            return address
    return None


def _is_person_row(data: dict[str, Any]) -> bool:
    return "address_json" in data and "content" not in data and "formality" not in data


def _address_fields(address: dict[str, Any] | None, geo_code: str, geo_country: str) -> dict[str, Any]:
    payload = filled_address(address_payload(address, geo_code, geo_country)) if address else None
    return {
        "address": address_text(payload),
        "address_json": payload,
    }


def _records_at(record: dict[str, Any], paths: tuple[str, ...]) -> list[dict[str, Any]]:
    for path in paths:
        value = _walk(record, path)
        if isinstance(value, list) and value:
            return [item for item in value if isinstance(item, dict)]
    return []


def _entrepreneur_power(record: dict[str, Any]) -> dict[str, Any] | None:
    for path in _ENTREPRENEUR_PREFIXES:
        person = _walk(record, path)
        if _identity(person):
            return {
                "roleEntreprise": "101",
                "libelleRoleEntreprise": "Entrepreneur",
                "actif": True,
                "individu": person,
            }
    return None


def _walk(data: dict[str, Any], path: str) -> Any:
    current: Any = data
    for part in path.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _identity(node: Any) -> dict[str, Any]:
    if not isinstance(node, dict):
        return {}
    person = node.get("descriptionPersonne")
    if isinstance(person, dict):
        return person
    if node.get("nom") or node.get("prenoms") or node.get("nomUsage"):
        return node
    return {}


def _person_name(person: dict[str, Any]) -> tuple[str, str]:
    first_name = _joined(person.get("prenoms"))
    last_name = _text(person.get("nomUsage") or person.get("nom"))
    return first_name, last_name


def _role(power: dict[str, Any]) -> tuple[str, str]:
    code = _text(power.get("roleEntreprise"))
    label = _text(power.get("libelleRoleEntreprise")) or _ROLE_LABELS.get(code, code)
    return code, label


def _titled(role: str | None, name: str) -> str:
    if role and name and name != role:
        return f"{role} — {name}"
    return name or role or "Officer"


def _ownership_resume(percentage: Any, voting: Any) -> str | None:
    parts = []
    if percentage not in (None, ""):
        parts.append(f"{percentage}% of capital")
    if voting not in (None, ""):
        parts.append(f"{voting}% of voting rights")
    return ", ".join(parts) or None


def _is_active(record: dict[str, Any]) -> bool:
    if "actif" in record:
        return bool(record.get("actif"))
    return not bool(record.get("dateFin") or record.get("dateDesactivation"))


def _joined(value: Any) -> str:
    if isinstance(value, list):
        return " ".join(item for item in (_text(part) for part in value) if item)
    return _text(value)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _first_nested(data: dict[str, Any], get_nested, paths: tuple[str, ...]) -> Any:
    for path in paths:
        value = get_nested(data, path)
        if value:
            return value
    return None


def description_text(data: dict[str, Any], get_nested) -> str | None:
    activite = _first_nested(data, get_nested, _ACTIVITY_PATHS)
    nature = _first_nested(data, get_nested, _LEGAL_NATURE_PATHS)
    parts = [part for part in (activite, nature) if part]
    return " - ".join(parts) if parts else None
