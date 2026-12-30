"""Members of the French parliament and government, from the open data of the National Assembly.

The Assembly publishes one archive, not an API for each person.
"""

from __future__ import annotations

import json
import re
import unicodedata
import zipfile
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from typing import Any

from providerkit.api import ApiError, DescriptionError

from ... import OrganizationAtlasProvider
from ..._archive import kept_file
from ..._http import ask
from ..._networks import account

_ARCHIVE = (
    "https://data.assemblee-nationale.fr/static/openData/repository/17/amo/tous_acteurs_mandats_organes_xi_legislature/"
    "AMO30_tous_acteurs_tous_mandats_tous_organes_historique.json.zip"
)
_LIMIT = 50
_GENDERS = {"M.": "male", "Mme": "female", "Mlle": "female"}
_ASSEMBLY = ("ASSEMBLEE", "Assemblée nationale", {"wikidata": "Q193582"})
# Other bodies known elsewhere: the Senate of the Fifth Republic.
_IDENTIFIERS = {"PO78718": {"wikidata": "Q215987"}}
_ASSEMBLY_BODIES = {"ASSEMBLEE", "BUREAU"}
# Roles to show before the committees, study groups and delegations.
_MAIN_BODIES = {
    "ASSEMBLEE",
    "BUREAU",
    "GOUVERNEMENT",
    "GP",
    "GROUPESENAT",
    "MINISTERE",
    "PARPOL",
    "PRESREP",
    "SENAT",
}
_PARLIAMENTS = {"ASSEMBLEE", "SENAT"}
_MISSION = "en mission"
_MEMBERS = ("membre", "titulaire", "suppléant", "député non-inscrit")
_CHAIRS = ("président", "co-président")
_MINISTERS = ("ministre", "secrétaire d'état", "garde des sceaux", "haut-commissaire", "haut commissaire")
# Addresses of the Assembly by type.
_CONTACTS = {"11": "phone", "12": "fax", "15": "email", "22": "website", "23": "website"}
_NETWORKS = {"24": "twitter", "25": "facebook", "29": "instagram", "30": "linkedin"}
_POSTAL = {"0", "1", "2"}


class AssembleeNationaleProvider(OrganizationAtlasProvider):
    name = "assemblee_nationale"
    display_name = "Assemblée nationale"
    description = "Members of parliament and of the government since 1997"
    documentation_url = "https://data.assemblee-nationale.fr/acteurs/historique-des-deputes"
    site_url = "https://data.assemblee-nationale.fr"
    geo_zone = "europe"
    geo_country = "france"
    geo_code = "FR"

    def search_person(self, query: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        words = _words(query)
        if not words:
            return []
        archive = _archive()
        found = [code for code, name in _names(archive).items() if words <= name]
        return [_person(_actor(archive, code)) for code in found[:_LIMIT]]

    def search_person_by_reference(self, code: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        actor = _known_actor(code)
        return [_person(actor)] if actor else []

    def get_person_roles(self, code: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        actor = _known_actor(code)
        mandates = _list(actor.get("mandats"), "mandat")
        return [role for mandate in mandates for role in _roles(_archive(), actor, mandate)]

    def get_person_data(self, code: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        return list(_data(_known_actor(code)))

    def get_person_identifiers(self, code: str, raw: bool = False, **kwargs: Any) -> list[dict[str, Any]]:
        actor = _known_actor(code)
        return list(_identifiers(actor)) if actor else []


# The archive


class _Archive:
    """An archive as it was on one day. Files are read one at a time."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._file = zipfile.ZipFile(path)
        self._entries = {name.rpartition("/")[2].removesuffix(".json"): name for name in self._file.namelist()}

    def codes(self) -> Iterator[str]:
        return (name.removeprefix("PA") for name in self._entries if re.fullmatch(r"PA\d+", name))

    def read(self, uid: str, kind: str) -> dict[str, Any]:
        name = self._entries.get(uid)
        return (json.loads(self._file.read(name)).get(kind) or {}) if name else {}


def _download(path: Path) -> None:
    path.write_bytes(ask(_ARCHIVE))
    if not zipfile.is_zipfile(path):
        raise ApiError("The National Assembly did not give an archive.")


def _archive() -> _Archive:
    path = kept_file("assemblee_nationale.zip", _download)
    return _opened(path, path.stat().st_mtime_ns)


@lru_cache(maxsize=1)
def _opened(path: Path, _version: int) -> _Archive:
    return _Archive(path)


@lru_cache(maxsize=1)
def _names(archive: _Archive) -> dict[str, set[str]]:
    names = {}
    for code in archive.codes():
        identity = _identity(_actor(archive, code))
        names[code] = _words(f"{_text(identity.get('prenom'))} {_text(identity.get('nom'))}")
    return names


def _actor(archive: _Archive, code: str) -> dict[str, Any]:
    return archive.read(f"PA{code}", "acteur")


@lru_cache(maxsize=2048)
def _body(archive: _Archive, uid: str) -> dict[str, Any]:
    return archive.read(uid, "organe")


# What the archive holds


def _known_actor(value: str) -> dict[str, Any]:
    """Return what the archive says of a person, or nothing when it does not know the code."""
    code = re.sub(r"^PA", "", str(value or "").strip().upper())
    if not code.isdecimal():
        raise DescriptionError("code", "needs a code such as 721908.")
    return _actor(_archive(), code)


def _words(text: str) -> set[str]:
    plain = "".join(char for char in unicodedata.normalize("NFKD", text) if not unicodedata.combining(char))
    return set(re.findall(r"\w+", plain.casefold()))


def _text(value: Any) -> str:
    """Return a text. An empty element of the original XML is an object."""
    if isinstance(value, dict):
        value = value.get("#text")
    return str(value).strip() if value not in (None, "") else ""


def _list(value: Any, name: str) -> list[dict[str, Any]]:
    items = value.get(name) if isinstance(value, dict) else None
    return [item for item in (items if isinstance(items, list) else [items]) if isinstance(item, dict)]


def _filled(values: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in values.items() if value not in (None, "", [], {})}


def _identity(actor: dict[str, Any]) -> dict[str, Any]:
    return (actor.get("etatCivil") or {}).get("ident") or {}


def _person(actor: dict[str, Any]) -> dict[str, Any]:
    identity = _identity(actor)
    code = _text(actor.get("uid")).removeprefix("PA")
    birth = (actor.get("etatCivil") or {}).get("infoNaissance") or {}
    first, last = _text(identity.get("prenom")), _text(identity.get("nom"))
    was_deputy = any(item.get("typeOrgane") == "ASSEMBLEE" for item in _list(actor.get("mandats"), "mandat"))
    return {
        "reference": code,
        "usual_name": f"{first} {last}".strip(),
        "first_name": first,
        "last_name": last,
        "description": _text((actor.get("profession") or {}).get("libelleCourant")),
        "gender": _GENDERS.get(_text(identity.get("civ"))),
        "birth_date": _text(birth.get("dateNais")),
        "birth_place": _text(birth.get("villeNais")),
        "death_date": _text((actor.get("etatCivil") or {}).get("dateDeces")),
        "url": f"https://www.assemblee-nationale.fr/dyn/deputes/PA{code}" if was_deputy else None,
        "metadata": _filled(
            {
                "birth_department": _text(birth.get("depNais")),
                "birth_country": _text(birth.get("paysNais")),
                "trigram": _text(identity.get("trigramme")),
            }
        ),
    }


def _roles(archive: _Archive, actor: dict[str, Any], mandate: dict[str, Any]) -> Iterator[dict[str, Any]]:
    references = (mandate.get("organes") or {}).get("organeRef")
    bodies = references if isinstance(references, list) else [references]
    for uid in filter(None, bodies):
        role = _role(actor, mandate, _body(archive, uid), uid)
        if len(bodies) > 1:
            role["reference"] = f"{role['reference']}-{uid}"
        role["metadata"] |= _filled({"substitute": _substitute(archive, mandate)})
        yield role


def _role(actor: dict[str, Any], mandate: dict[str, Any], body: dict[str, Any], uid: str) -> dict[str, Any]:
    body_type = _text(mandate.get("typeOrgane"))
    quality = mandate.get("infosQualite") or {}
    code = _text(quality.get("codeQualite")) or "membre"
    name = _text(body.get("libelle"))
    details = {"body": name, "body_code": uid} if body_type in _ASSEMBLY_BODIES else {}
    organization = _ASSEMBLY if body_type in _ASSEMBLY_BODIES else (uid, name, _IDENTIFIERS.get(uid, {}))
    term = mandate.get("mandature") or {}
    return {
        "reference": _text(mandate.get("uid")),
        "title": _title(actor, body_type, quality),
        "role": _suggested_role(body_type, code),
        "role_code": f"{body_type}:{code}",
        "body_type": body_type,
        "is_main": body_type in _MAIN_BODIES and code != _MISSION,
        "organization_code": organization[0],
        "organization_name": organization[1],
        "organization_identifiers": organization[2],
        "valid_from": _text(mandate.get("dateDebut")),
        "valid_to": _text(mandate.get("dateFin")),
        "took_office_on": _text(term.get("datePriseFonction")),
        "end_reason": _text(term.get("causeFin")),
        "metadata": _filled(
            {
                **details,
                "legislature": _text(mandate.get("legislature")),
                "published_on": _text(mandate.get("datePublication")),
                "mission": _text(mandate.get("libelle")),
                "body_started_on": _text((body.get("viMoDe") or {}).get("dateDebut")),
                "body_ended_on": _text((body.get("viMoDe") or {}).get("dateFin")),
                **_election(mandate.get("election") or {}),
            }
        ),
    }


def _election(election: dict[str, Any]) -> dict[str, str]:
    place = election.get("lieu") or {}
    return {
        "constituency_region": _text(place.get("region")),
        "constituency_department": _text(place.get("departement")),
        "constituency_department_code": _text(place.get("numDepartement")),
        "constituency_number": _text(place.get("numCirco")),
        "constituency_code": _text(election.get("refCirconscription")),
        "start_reason": _text(election.get("causeMandat")),
    }


def _substitute(archive: _Archive, mandate: dict[str, Any]) -> str:
    names = []
    for item in _list(mandate.get("suppleants"), "suppleant"):
        code = _text(item.get("suppleantRef")).removeprefix("PA")
        identity = _identity(_actor(archive, code)) if code else {}
        names.append(f"{_text(identity.get('prenom'))} {_text(identity.get('nom'))}".strip())
    return ", ".join(filter(None, names))


def _title(actor: dict[str, Any], body_type: str, quality: dict[str, Any]) -> str:
    title = _text(quality.get("libQualiteSex")) or _text(quality.get("libQualite")) or _text(quality.get("codeQualite"))
    if body_type == "ASSEMBLEE" and title.casefold() in ("", "membre"):
        # The archive only says "membre" of the Assembly.
        return "Députée" if _GENDERS.get(_text(_identity(actor).get("civ"))) == "female" else "Député"
    # "Membre du" goes before the name of the body.
    title = re.sub(r"\s+(du|des|de la|de l['’]|de|d['’]|à la|au|auprès du)$", "", title, flags=re.IGNORECASE)
    return title[:1].upper() + title[1:]


def _suggested_role(body_type: str, code: str) -> str | None:
    quality = code.casefold()
    if body_type == "PRESREP":
        return "head_of_state"
    if quality == "premier ministre":
        return "head_of_government"
    if body_type == "GOUVERNEMENT" or quality.startswith(_MINISTERS):
        return "minister"
    if body_type in _PARLIAMENTS:
        return "member_of_parliament"
    if quality in _CHAIRS:
        return "chair"
    # What this file does not know is left to the references of the project.
    return "member" if quality.startswith(_MEMBERS) else None


def _data(actor: dict[str, Any]) -> Iterator[dict[str, Any]]:
    job = actor.get("profession") or {}
    category = job.get("socProcINSEE") or {}
    birth = (actor.get("etatCivil") or {}).get("infoNaissance") or {}
    for field, value in (
        ("occupation", job.get("libelleCourant")),
        ("socio_professional_category", category.get("catSocPro")),
        ("socio_professional_family", category.get("famSocPro")),
        ("birth_place", birth.get("villeNais")),
    ):
        if _text(value):
            yield {"field": field, "value": _text(value)}
    for address in _list(actor.get("adresses"), "adresse"):
        kind = _text(address.get("type"))
        contact = "postal_address" if kind in _POSTAL else _CONTACTS.get(kind) or _NETWORKS.get(kind)
        value, url = _postal_address(address) if kind in _POSTAL else _text(address.get("valElec")), None
        if value and kind in _NETWORKS:
            value, url = account(_NETWORKS[kind], value)
        if contact and value:
            yield {
                "field": contact,
                "value": value,
                "url": url,
                "metadata": {"reference": _text(address.get("uid")), "label": _text(address.get("typeLibelle"))},
            }


def _postal_address(address: dict[str, Any]) -> str:
    street = " ".join(filter(None, (_text(address.get(name)) for name in ("numeroRue", "nomRue"))))
    town = " ".join(filter(None, (_text(address.get(name)) for name in ("codePostal", "ville"))))
    if not town:
        return ""
    parts = (_text(address.get("intitule")), street, _text(address.get("complementAdresse")), town)
    return ", ".join(part.rstrip(",") for part in parts if part)


def _identifiers(actor: dict[str, Any]) -> Iterator[dict[str, Any]]:
    code = _text(actor.get("uid")).removeprefix("PA")
    yield {"identifier_type": "assemblee_nationale", "code": code, "label": "Assemblée nationale"}
    page = _text(actor.get("uri_hatvp"))
    slug = page.rstrip("/").rpartition("/")[2]
    if slug:
        yield {
            "identifier_type": "hatvp",
            "code": slug,
            "label": "Haute Autorité pour la transparence de la vie publique",
            "url": page,
        }
