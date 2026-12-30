from django.contrib.contenttypes.models import ContentType
from django.db import models, router, transaction

from ..country_codes import GLOBAL_COUNTRY_CODE
from ..reference_codes import normalize_reference_code

PARTY_ROLE_CATEGORY = "Party role"
OFFICER = "OFFICER"
BENEFICIAL_OWNER = "BENEFICIAL_OWNER"
_NOT_OFFICES = (BENEFICIAL_OWNER, "MEMBER", "REPRESENTATIVE", "STUDENT")


def party_role(code: str):
    """Return the reference of a role, created without a description when it is not loaded yet."""
    from ..models.reference import OrganizationAtlasReference, OrganizationAtlasReferenceCategory

    reference, _created = OrganizationAtlasReference.objects.get_or_create(
        category=OrganizationAtlasReferenceCategory.for_name(PARTY_ROLE_CATEGORY, GLOBAL_COUNTRY_CODE),
        code=normalize_reference_code(code),
        defaults={"display_code": code.lower(), "source": "organizationatlas"},
    )
    return reference


class OrganizationAtlasPartyRoleQuerySet(models.QuerySet):
    def of_people(self):
        """Roles that people hold in organizations."""
        from ..models.organization import OrganizationAtlasOrganization
        from ..models.person import OrganizationAtlasPerson

        return self.filter(
            subject_content_type=ContentType.objects.get_for_model(OrganizationAtlasOrganization),
            party_content_type=ContentType.objects.get_for_model(OrganizationAtlasPerson),
        )

    def to_complete(self):
        """Roles whose organization, or other subject, is not known yet."""
        return self.filter(subject_object_id__isnull=True)

    def of_kind(self, kind: str):
        """Beneficial owners for ``owner``, every office for ``officer``."""
        if kind == "owner":
            return self.filter(role__code=BENEFICIAL_OWNER)
        return self.exclude(role__code__in=_NOT_OFFICES)


class OrganizationAtlasPartyRoleManager(models.Manager.from_queryset(OrganizationAtlasPartyRoleQuerySet)):  # type: ignore[misc]
    def create_with_person(self, *, person: dict, role, **values):
        """Create a new person along with its first role, given as a reference or a code."""
        from ..models.person import OrganizationAtlasPerson

        shared = {name: values[name] for name in ("source", "country_code") if name in values}
        using = self._db or router.db_for_write(self.model)
        with transaction.atomic(using=using):
            record = OrganizationAtlasPerson.objects.using(using).create(**{**shared, **person})
            reference = party_role(role) if isinstance(role, str) else role
            return self.using(using).create(party=record, role=reference, **values)
