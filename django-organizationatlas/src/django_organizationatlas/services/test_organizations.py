"""Create the debug panel of public test organizations."""

from django.db import IntegrityError
from django.db.models import Q

from ..models import OrganizationAtlasOrganization
from ..models.virtuals.organization import OrganizationAtlasVirtualOrganization

TEST_ORGANIZATIONS = (
    {"kind": "SAS", "name": "DOCTOLIB", "code": "794598813"},
    {"kind": "SAS", "name": "OVH", "code": "424761419"},
    {"kind": "SAS", "name": "DECATHLON FRANCE", "code": "500569405"},
    {"kind": "SARL", "name": "DANDIS", "code": "484869854"},
    {"kind": "SARL", "name": "LC COMM", "code": "450394812"},
    {"kind": "SARL", "name": "SARL FRANPRIX ACHERES", "code": "751497199"},
    {"kind": "SA", "name": "DANONE", "code": "552032534"},
    {"kind": "SA", "name": "ORANGE", "code": "380129866"},
    {"kind": "SA", "name": "BOURSORAMA", "code": "351058151"},
    {"kind": "SCI", "name": "SCI LES TILLEULS", "code": "419692553"},
    {"kind": "SCI", "name": "SCI LES TILLEULS", "code": "417965530"},
    {"kind": "SCI", "name": "SCI VUITTON", "code": "800622946"},
    {"kind": "SCIC", "name": "TELECOOP", "code": "882755655"},
    {"kind": "SCIC", "name": "COOPIMMO", "code": "692044191"},
    {"kind": "SCIC", "name": "HABITAT & PARTAGE", "code": "815393376"},
    {"kind": "SNC", "name": "LIDL", "code": "343262622"},
    {"kind": "SNC", "name": "LEROY MERLIN GSB", "code": "408957363"},
    {"kind": "SNC", "name": "CARREFOUR DRIVE", "code": "519514574"},
    {"kind": "association", "name": "CROIX ROUGE FRANCAISE", "code": "W751004076"},
    {"kind": "association", "name": "SECOURS CATHOLIQUE", "code": "W751013956"},
    {"kind": "association", "name": "MEDECINS DU MONDE", "code": "W751063470"},
    {"kind": "fondation", "name": "FONDATION DE FRANCE", "code": "784314908"},
    {"kind": "fondation", "name": "FONDATION ARC", "code": "752064949"},
    {"kind": "fondation", "name": "FONDATION APPRENTIS D'AUTEUIL", "code": "775688799"},
)

_IDENTIFIER_FIELDS = ("reference", "siren", "siret", "rna")


def create_test_organizations():
    """Search each test identifier and create the missing organizations."""
    created = []
    skipped = []
    missing = []
    errors = []
    for item in TEST_ORGANIZATIONS:
        code = item["code"]
        try:
            virtual = find_provider_organization(code)
        except Exception as exc:
            errors.append(f"{code}: {exc}")
            continue
        existing = existing_organization(code, virtual)
        if existing is not None:
            skipped.append(_store_legal_code(existing, code))
            continue
        if virtual is None:
            missing.append(code)
            continue
        try:
            created.append(virtual.create_organization())
        except IntegrityError:
            existing = existing_organization(code, virtual)
            if existing is None:
                errors.append(f"{code}: organization already exists")
            else:
                skipped.append(existing)
        except Exception as exc:
            errors.append(f"{code}: {exc}")
    return {
        "created": created,
        "skipped": skipped,
        "missing": missing,
        "errors": errors,
    }


def find_provider_organization(code):
    """Return the provider result whose identifier matches the given code."""
    needle = str(code or "").strip().upper()
    if not needle:
        return None
    matches = [
        item
        for item in OrganizationAtlasVirtualOrganization.objects.search_organization(query=code)
        if needle in _virtual_identifiers(item)
    ]
    for item in matches:
        if str(getattr(item, "reference", "") or "").strip().upper() == needle:
            return item
    return matches[0] if matches else None


def existing_organization(code, virtual=None):
    """Return a stored organization that already carries this identifier."""
    identifiers = {str(code or "").strip()}
    if virtual is not None:
        identifiers.update(_virtual_identifiers(virtual))
    identifiers.discard("")
    if not identifiers:
        return None
    country_code = getattr(virtual, "country_code", None) or "FR"
    query = Q(code__in=identifiers) | Q(to_organizationatlasdata__value__in=identifiers)
    for identifier in identifiers:
        if identifier.isdigit() and len(identifier) == 9:
            query |= Q(code__startswith=identifier)
    return (
        OrganizationAtlasOrganization.objects.filter(is_duplicate=False, country_code=country_code)
        .filter(query)
        .distinct()
        .first()
    )


def _store_legal_code(organization, code):
    """Keep a SIREN organization on the legal-unit code when a SIRET was stored."""
    siren = str(code or "").strip()
    stored = str(organization.code or "").strip()
    if not (
        siren.isdigit() and len(siren) == 9 and stored.isdigit() and len(stored) == 14 and stored.startswith(siren)
    ):
        return organization
    conflict = (
        OrganizationAtlasOrganization.objects.filter(
            country_code=organization.country_code,
            code=siren,
            is_duplicate=False,
        )
        .exclude(pk=organization.pk)
        .exists()
    )
    if conflict:
        return organization
    organization.code = siren
    organization.save()
    return organization


def _virtual_identifiers(virtual):
    values = set()
    for name in _IDENTIFIER_FIELDS:
        value = str(getattr(virtual, name, "") or "").strip().upper()
        if value:
            values.add(value)
    return values
