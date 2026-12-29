import re

from django.db import models
from django.db.models import Count, IntegerField, OuterRef, Prefetch, Q, Subquery


# Registers whose code can be the main code of a French organization.
FRENCH_CODES = {"siren": r"\d{9}", "siret": r"\d{14}", "rna": r"W[0-9A-Z]{9}"}


def french_code(scheme: str, code: str) -> bool:
    """Whether a main code of a French organization belongs to this register."""
    pattern = FRENCH_CODES.get(scheme)
    return bool(pattern and re.fullmatch(pattern, code.upper()))


class OrganizationAtlasOrganizationQuerySet(models.QuerySet):
    def with_code(self, scheme: str, code: str):
        """Organizations that a register identifies by this code, main code included."""
        from ..models.data import OrganizationAtlasOrganizationData
        from .data import normalize_code

        rows = OrganizationAtlasOrganizationData.objects.using(self.db).with_code(scheme, code)
        code = normalize_code(code)
        found = Q(pk__in=rows.values("object_id")) | Q(source__iexact=scheme.strip(), code=code)
        if french_code(scheme.strip().lower(), code):
            spaced = re.sub(r"^(\d{3})(\d{3})(\d{3})", r"\1 \2 \3 ", code).strip()
            found |= Q(country_code="FR", code__in=[code, spaced])
        return self.filter(found)

    def with_same_code_count(self):
        """Count all organizations with the same code, including this one."""
        counts = (
            self.model._base_manager.using(self.db)
            .filter(code=OuterRef("code"))
            .order_by()
            .values("code")
            .annotate(total=Count("pk"))
            .values("total")
        )
        return self.annotate(
            sql_same_code_count=Subquery(counts, output_field=IntegerField()),
        )

    def with_headquarters(self):
        from ..models.address import OrganizationAtlasAddress

        return self.prefetch_related(
            Prefetch(
                "to_organizationatlasaddress",
                queryset=OrganizationAtlasAddress.objects.organization_owned().filter(
                    is_headquarters=True,
                    valid_to__isnull=True,
                ),
                to_attr="prefetched_headquarters",
            )
        )


OrganizationAtlasOrganizationManager = models.Manager.from_queryset(OrganizationAtlasOrganizationQuerySet)
