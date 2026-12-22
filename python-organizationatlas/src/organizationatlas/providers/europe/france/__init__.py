import re
from typing import Any

from .... import _f
from .. import OrganizationAtlasEuropeProvider
from . import kinds

FRANCE_SEARCH_FIELDS = {
    "siren": _f("SIREN", description="SIREN number (9 digits, French organization identifier)"),
    "siret": _f("SIRET", description="SIRET number (14 digits, French establishment identifier)"),
    "nic": _f("NIC", description="Establishment NIC, the last five digits of the SIRET"),
    "rna": _f("RNA", description="RNA number (W + 9 digits, French association identifier)"),
    "isin": _f("ISIN", description="ISIN code of a listed organization"),
    "ticker": _f("Ticker", description="Market ticker of a listed organization"),
    "ape": _f("Core business", description="APE code (French activity code, NAF)"),
    "ape_noun": _f("Ape noun", description="APE nomenclature (e.g., NAFRev2)"),
    "legalform": _f("Legal form", description="Legal form code or description"),
    "category": _f(
        "Organization category",
        description="Organization size category (PME, ETI, GE, MIC)",
    ),
    "slice_effective": _f(
        "Headcount bracket",
        description="Employee headcount bracket code (INSEE tranche d'effectifs)",
    ),
    "registry_type": _f("Registry type"),
    "registry_authority": _f("Registry authority"),
    "since": _f("Since", "date", "Organization creation date"),
    "is_headquarters": _f(
        "Headquarters",
        "bool",
        "Whether the returned address is the registered headquarters",
    ),
    "organization_type": _f(
        "Organization type",
        description="Functional type inferred from the registry, such as association",
    ),
    "stakeholder_kind": _f(
        "Stakeholder kind",
        description="Name of the holders inferred from the legal form, such as shareholder or associate",
    ),
    "stock_kind": _f(
        "Stock kind",
        description="Instrument inferred from the legal form, such as shares or voice",
    ),
}

FRANCE_PUBLICATION_FIELDS = {
    "siren": _f("SIREN", description="SIREN number (9 digits, French organization identifier)"),
}

# First two digits of an INSEE legal-form code, when the registry implies a type.
_LEGAL_FORM_TYPES = {
    "24": "trust",
    "51": "cooperative",
    "52": "partnership",
    "53": "partnership",
    "63": "cooperative",
    "71": "government",
    "72": "government",
    "73": "government",
    "74": "government",
    "92": "association",
    "93": "foundation",
}

# (pattern, max_length, uppercase)
_CODE_PATTERNS: dict[str, tuple[str, int, bool]] = {
    "siret": (r"^\d{14}$", 14, False),
    "siren": (r"^\d{9}$", 9, False),
    "rna": (r"^[Ww]\d{9}$", 10, True),
}


class OrganizationAtlasFranceProvider(OrganizationAtlasEuropeProvider):
    geo_code = "FR"
    geo_country = "france"
    abstract = True
    services_fields = {
        "search_organization": FRANCE_SEARCH_FIELDS,
        "search_organization_by_reference": FRANCE_SEARCH_FIELDS,
        "get_regulated_financial_publications": FRANCE_PUBLICATION_FIELDS,
        "get_legal_publications": FRANCE_PUBLICATION_FIELDS,
        "get_legal_documents": FRANCE_PUBLICATION_FIELDS,
        "get_accounting_documents": FRANCE_PUBLICATION_FIELDS,
        "get_administrative_data": FRANCE_PUBLICATION_FIELDS,
        "get_organization_officers": FRANCE_PUBLICATION_FIELDS,
        "get_ultimate_beneficial_owners": FRANCE_PUBLICATION_FIELDS,
    }

    # ------------------------------------------------------------------ #
    # Code validation & formatting                                         #
    # ------------------------------------------------------------------ #

    def _clean_code(self, code: str, upper: bool = False) -> str:
        if not code:
            return ""
        if upper:
            code = code.upper()
        return re.sub(r"[\s-]", "", code)

    def _matches_pattern(self, code: str, kind: str) -> bool:
        pattern, _, upper = _CODE_PATTERNS[kind]
        return bool(re.match(pattern, self._clean_code(code, upper)))

    def _format_code(self, code: str, kind: str) -> str:
        _, _, upper = _CODE_PATTERNS[kind]
        return self._clean_code(code, upper)

    def is_siret(self, query: str) -> bool:
        return bool(query) and self._matches_pattern(query, "siret")

    def is_siren(self, query: str) -> bool:
        return bool(query) and self._matches_pattern(query, "siren")

    def is_rna(self, query: str) -> bool:
        return bool(query) and self._matches_pattern(query, "rna")

    def _validate_siren(self, siren: str) -> bool:
        return self._matches_pattern(siren, "siren")

    def _format_siret(self, siret: str) -> str:
        return self._format_code(siret, "siret")

    def _format_siren(self, siren: str) -> str:
        return self._format_code(siren, "siren")

    def _format_rna(self, rna: str) -> str:
        return self._format_code(rna, "rna")

    def _detect_code_type(self, code: str) -> str | None:
        for kind in ("siret", "siren", "rna"):
            if self._matches_pattern(code, kind):
                return kind
        return None

    def _siren_from_code(self, code: str) -> str | None:
        if self.is_siren(code):
            return self._format_siren(code)
        if self.is_siret(code):
            return self._format_siret(code)[:9]
        return None

    # ------------------------------------------------------------------ #
    # Address helpers                                                      #
    # ------------------------------------------------------------------ #

    def _street_line(
        self,
        numero: Any,
        type_voie: Any,
        libelle: Any,
        repetition: Any = None,
    ) -> str | None:
        parts = [part for part in (numero, repetition, type_voie, libelle) if part not in (None, "")]
        return " ".join(str(part) for part in parts) if parts else None

    def _build_address_str(
        self,
        numero: Any,
        type_voie: Any,
        libelle: Any,
        code_postal: Any,
        commune: Any,
        country: str | None = None,
        *,
        repetition: Any = None,
    ) -> str | None:
        parts: list[str] = []
        line1 = self._street_line(numero, type_voie, libelle, repetition)
        if line1:
            parts.append(line1)
        if code_postal:
            parts.append(str(code_postal))
        if commune:
            parts.append(str(commune))
        if country:
            parts.append(country)
        return ", ".join(parts) if parts else None

    def _build_address_json(
        self,
        numero: Any,
        type_voie: Any,
        libelle: Any,
        code_postal: Any,
        commune: Any,
        *,
        repetition: Any = None,
        address_line2: Any = None,
        sorting_code: Any = None,
        po_box: Any = None,
        country: Any = None,
        country_code: Any = None,
    ) -> dict[str, Any] | None:
        address_line1 = self._street_line(numero, type_voie, libelle, repetition)
        extras = {
            "address_line2": self._filled(address_line2),
            "sorting_code": self._filled(sorting_code),
            "po_box": self._filled(po_box),
        }
        if not address_line1 and not code_postal and not commune and not any(extras.values()):
            return None
        payload = {
            "address_line1": address_line1,
            "postal_code": code_postal,
            "city": commune,
            "country": self._filled(country, lower=True) or self.geo_country,
            "country_code": self._filled(country_code) or self.geo_code,
        }
        if repetition not in (None, ""):
            payload["number"] = str(repetition).strip()
        payload.update({key: value for key, value in extras.items() if value})
        return payload

    @staticmethod
    def _filled(value: Any, *, lower: bool = False) -> str | None:
        if value in (None, ""):
            return None
        text = str(value).strip()
        if not text:
            return None
        return text.lower() if lower else text

    @classmethod
    def _cedex(cls, code: Any, label: Any) -> str | None:
        parts = []
        for value in (code, label):
            text = cls._filled(value)
            if text and text not in parts:
                parts.append(text)
        return " ".join(parts) or None

    # ------------------------------------------------------------------ #
    # ProviderKit hook                                                     #
    # ------------------------------------------------------------------ #

    def get_normalize_source_field(self, data: dict[str, Any]) -> str | None:
        reference = self._fr_value(data, "reference")
        if reference not in (None, ""):
            detected = self._detect_code_type(str(reference))
            if detected:
                return detected
        cache = self._service_results_cache.get("search_organization_by_reference", {})
        kwargs = cache.get("kwargs", {})
        code = kwargs.get("code", "")
        return self._detect_code_type(code)

    def _fr_value(self, data: dict[str, Any], field: str) -> Any:
        paths = getattr(self, "fields_associations", {}).get(field)
        if not paths:
            return None
        value = self._get_nested_value(data, paths)
        if value in (None, ""):
            return None
        return value

    def _format_since(self, value: Any) -> str | None:
        if value in (None, ""):
            return None
        text = str(value).strip()
        match = re.match(r"^(\d{4}-\d{2}-\d{2})", text)
        if match:
            return match.group(1)
        return text or None

    def get_normalize_ape(self, data: dict[str, Any]) -> str | None:
        value = self._fr_value(data, "ape")
        if value is None:
            return None
        return str(value).strip() or None

    def get_normalize_ape_noun(self, data: dict[str, Any]) -> str | None:
        value = self._fr_value(data, "ape_noun")
        if value in (None, ""):
            return None
        return str(value).strip() or None

    def get_normalize_denomination(self, data: dict[str, Any]) -> str | None:
        paths = getattr(self, "fields_associations", {}).get("denomination")
        if isinstance(paths, str):
            paths = (paths,)
        for path in paths or ():
            value = self._get_nested_value(data, path)
            if value in (None, ""):
                continue
            text = str(value).strip()
            if text:
                return text
        return None

    def get_normalize_legalform(self, data: dict[str, Any]) -> str | None:
        value = self._fr_value(data, "legalform")
        if value is None:
            return None
        return str(value).strip() or None

    def get_normalize_nic(self, data: dict[str, Any]) -> str | None:
        explicit = self._five_digits(self._plain(data, "nic"))
        if explicit:
            return explicit
        siret = self._plain(data, "siret")
        if siret in (None, ""):
            return None
        digits = re.sub(r"\D", "", str(siret))
        if len(digits) < 14:
            return None
        return digits[-5:]

    @staticmethod
    def _five_digits(value: Any) -> str | None:
        if value in (None, ""):
            return None
        digits = re.sub(r"\D", "", str(value))
        if len(digits) != 5:
            return None
        return digits

    def get_normalize_organization_type(self, data: dict[str, Any]) -> str | None:
        if self._plain(data, "rna"):
            return "association"
        legal_form = self.get_normalize_legalform(data)
        if not legal_form:
            return None
        digits = re.sub(r"\D", "", legal_form)
        if len(digits) < 2:
            return None
        return _LEGAL_FORM_TYPES.get(digits[:2])

    def get_normalize_stakeholder_kind(self, data: dict[str, Any]) -> str | None:
        return kinds.stakeholder_kind(
            self.get_normalize_legalform(data),
            self._plain(data, "rna"),
        )

    def get_normalize_stock_kind(self, data: dict[str, Any]) -> str | None:
        return kinds.stock_kind(
            self.get_normalize_legalform(data),
            self._plain(data, "rna"),
        )

    def get_normalize_category(self, data: dict[str, Any]) -> str | None:
        value = self._fr_value(data, "category")
        if value is None:
            return None
        return str(value).strip() or None

    def get_normalize_slice_effective(self, data: dict[str, Any]) -> str | None:
        value = self._fr_value(data, "slice_effective")
        if value is None:
            return None
        return str(value).strip() or None

    def get_normalize_since(self, data: dict[str, Any]) -> str | None:
        return self._format_since(self._fr_value(data, "since"))

    def get_normalize_registry_type(self, data: dict[str, Any]) -> str | None:
        value = self._fr_value(data, "registry_type")
        if not isinstance(value, str) or not value.strip():
            return None
        return value.strip()

    def get_normalize_registry_authority(self, data: dict[str, Any]) -> str | None:
        value = self._fr_value(data, "registry_authority")
        if value is None:
            return None
        return str(value).strip() or None

    def get_normalize_isin(self, data: dict[str, Any]) -> str | None:
        return self._plain(data, "isin")

    def get_normalize_ticker(self, data: dict[str, Any]) -> str | None:
        return self._plain(data, "ticker")

    def _plain(self, data: dict[str, Any], field: str) -> str | None:
        value = self._fr_value(data, field)
        if value is None:
            return None
        return str(value).strip() or None

    def get_normalize_is_headquarters(self, data: dict[str, Any]) -> bool:
        return self._as_bool(self._fr_value(data, "is_headquarters"))

    @staticmethod
    def _as_bool(value: Any) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "oui", "o"}
        return False


_RESUME_LIMIT = 400


def text(value: Any) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, list):
        value = value[0] if value else None
    if value in (None, ""):
        return None
    cleaned = str(value).strip()
    return cleaned or None


def resume(value: Any) -> str | None:
    raw = text(value)
    if not raw:
        return None
    cleaned = re.sub(r"\s+", " ", raw).strip()
    if len(cleaned) <= _RESUME_LIMIT:
        return cleaned
    cut = cleaned[:_RESUME_LIMIT].rsplit(" ", 1)[0]
    return cut or cleaned[:_RESUME_LIMIT]


def bodacc_pdf(record: dict[str, Any]) -> tuple[str | None, str | None]:
    """Return the official BODACC unit PDF URL and filename when one is published."""
    published = text(record.get("ispdf_unitaire"))
    if not published or published.lower() not in {"oui", "yes", "1", "true"}:
        return None, None
    bulletin = text(record.get("publicationavis"))
    parution = text(record.get("parution"))
    dateparution = text(record.get("dateparution"))
    notice = record.get("numeroannonce")
    folder = record.get("pdf_parution_subfolder")
    if not bulletin or not parution or not dateparution or notice in (None, "") or folder in (None, ""):
        return None, None
    filename = f"BODACC_{bulletin}_PDF_Unitaire_{parution}_{int(notice):05d}.pdf"
    url = (
        "https://www.bodacc.fr/telechargements/COMMERCIALES/PDF/"
        f"{bulletin}/{dateparution[:4]}/{parution}/{folder}/{filename}"
    )
    return url, filename
