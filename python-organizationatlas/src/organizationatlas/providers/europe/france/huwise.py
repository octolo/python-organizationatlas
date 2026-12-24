from typing import Any, cast

import requests

from organizationatlas.providers import remember_reference_lookup

from . import OrganizationAtlasFranceProvider


def _escape_search_phrase(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


class HuwiseProvider(OrganizationAtlasFranceProvider):
    name = "huwise"
    display_name = "Huwise"
    description = "Open data platform aggregating French public datasets"
    required_packages = ["requests"]
    config_keys = ["SIREN_DATASET_ID", "BASE_URL"]
    config_defaults = {
        "SIREN_DATASET_ID": "economicref-france-sirene-v3",
        "BASE_URL": "https://hub.huwise.com",
    }
    documentation_url = "https://docs.huwise.com"
    site_url = "https://huwise.com"
    status_url = None
    priority = 3

    fields_associations = {
        "denomination": (
            "denominationunitelegale",
            "denominationusuelleetablissement",
            "nomunitelegale",
        ),
        "reference": ("identifiantassociationunitelegale", "siren", "siret"),
        "siren": "siren",
        "siret": "siret",
        "nic": "nic",
        "rna": "identifiantassociationunitelegale",
        "ape": "activiteprincipaleunitelegale",
        "ape_noun": "nomenclatureactiviteprincipaleunitelegale",
        "legalform": "categoriejuridiqueunitelegale",
        "category": "categorieentreprise",
        "slice_effective": "trancheeffectifsunitelegale",
        "since": "datecreationunitelegale",
        "address": (
            "numerovoieetablissement",
            "typevoieetablissement",
            "libellevoieetablissement",
            "codepostaletablissement",
            "libellecommuneetablissement",
        ),
    }

    def _get_address_parts(self, data: dict[str, Any]) -> tuple:
        return (
            self._get_nested_value(data, "numerovoieetablissement"),
            self._get_nested_value(data, "typevoieetablissement"),
            self._get_nested_value(data, "libellevoieetablissement"),
            self._get_nested_value(data, "codepostaletablissement"),
            self._get_nested_value(data, "libellecommuneetablissement"),
        )

    def get_normalize_is_headquarters(self, data: dict[str, Any]) -> bool:
        flag = data.get("etablissementSiege")
        if flag is None:
            flag = data.get("etablissementsiege")
        return self._as_bool(flag)

    def _repetition(self, data: dict[str, Any]) -> Any:
        return self._get_nested_value(data, "indicerepetitionetablissement")

    def _address_details(self, data: dict[str, Any]) -> dict[str, Any]:
        return {
            "address_line2": self._get_nested_value(data, "complementadresseetablissement"),
            "sorting_code": self._cedex(
                self._get_nested_value(data, "codecedexetablissement"),
                self._get_nested_value(data, "libellecedexetablissement"),
            ),
            "po_box": self._get_nested_value(data, "distributionspecialeetablissement"),
            "country": self._get_nested_value(data, "libellepaysetrangeretablissement"),
            "country_code": self._get_nested_value(data, "codepaysetrangeretablissement"),
        }

    def get_normalize_address_json(self, data: dict[str, Any]) -> dict[str, Any] | None:
        return self._build_address_json(
            *self._get_address_parts(data),
            repetition=self._repetition(data),
            **self._address_details(data),
        )

    def get_normalize_address(self, data: dict[str, Any]) -> str | None:
        return self._build_address_str(*self._get_address_parts(data), repetition=self._repetition(data))

    def _call_api(self, where: str) -> dict[str, Any]:
        dataset_id = self._get_config_or_env("SIREN_DATASET_ID", default="economicref-france-sirene-v3")
        base_url = self._get_config_or_env("BASE_URL", default="https://hub.huwise.com")
        url = f"{base_url}/api/explore/v2.1/catalog/datasets/{dataset_id}/records/"
        params: dict[str, str | int] = {
            "where": where,
            "limit": 20,
            "lang": "fr",
            "offset": 0,
            "timezone": "Europe/Paris",
        }
        response = requests.get(url, params=params, headers={}, timeout=10)
        response.raise_for_status()
        return cast("dict[str, Any]", response.json())

    def search_organization(self, query: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        if not query:
            return []
        if self._detect_code_type(query):
            result = self.search_organization_by_reference(query, raw=raw, **kwargs)
            return [result] if result else []
        data = self._call_api(f'search("{_escape_search_phrase(query)}")')
        return cast("list[dict[str, Any]]", data.get("results", []))

    @remember_reference_lookup
    def search_organization_by_reference(self, code: str, raw: bool = False, **kwargs: Any) -> dict[str, Any] | None:
        if not code:
            return None
        code_type = self._detect_code_type(code)
        if not code_type:
            return None
        field = {
            "siren": "siren",
            "siret": "siret",
            "rna": "identifiantassociationunitelegale",
        }[code_type]
        code_clean = self._clean_code(code, upper=code_type == "rna")
        data = self._call_api(f'{field}="{_escape_search_phrase(code_clean)}"')
        results = [row for row in data.get("results", []) if isinstance(row, dict)]
        if code_type in {"siren", "rna"}:
            headquarters = next((row for row in results if self.get_normalize_is_headquarters(row)), None)
            if headquarters is not None:
                return headquarters
        return results[0] if results else None
