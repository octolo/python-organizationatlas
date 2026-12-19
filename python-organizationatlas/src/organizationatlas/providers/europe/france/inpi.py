import logging
from http import HTTPStatus
from typing import Any, cast

import requests

from . import OrganizationAtlasFranceProvider

logger = logging.getLogger(__name__)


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
        self._token = str(token)
        return self._token

    def _call_api(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any] | list[dict[str, Any]] | None:
        token = self._get_token()
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        response = requests.get(url, headers=headers, params=params, timeout=10)
        if response.status_code == HTTPStatus.UNAUTHORIZED:
            self._token = None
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

    def get_normalize_reference(self, data: dict[str, Any]) -> str | None:
        # Document rows already carry their own identifier. The company mapping
        # would otherwise replace it with the SIREN.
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
            person = content.get(person_key)
            if not isinstance(person, dict):
                continue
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
        addr = self._address_record(data)
        if not addr:
            return None
        return filled_address(address_payload(addr, self.geo_code, self.geo_country))

    def get_normalize_address(self, data: dict[str, Any]) -> str | None:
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
        logger.warning("INPI rate limit reached (HTTP 429). This address is temporarily blocked.")

    def _raise_for_status(self, response: requests.Response) -> None:
        self._warn_if_rate_limited(response)
        if response.status_code == HTTPStatus.TOO_MANY_REQUESTS:
            raise RuntimeError("INPI rate limit reached (HTTP 429). This address is temporarily blocked.")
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
            self._token = None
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
        if repetition and f" {repetition} " not in f" {voie} ":
            return f"{numero} {repetition}{voie[len(numero) :]}"
        return voie
    parts = [part for part in (numero, repetition, type_voie, voie) if part]
    return " ".join(parts) or None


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


def _day(value: Any) -> str | None:
    text = str(value or "").strip()
    return text[:10] if len(text) >= 10 else None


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
