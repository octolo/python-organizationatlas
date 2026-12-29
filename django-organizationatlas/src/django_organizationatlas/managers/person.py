from django.db import models
from django.db.models import Q

from .data import normalize_code
from .reference import IDENTIFIER_CATEGORY


class OrganizationAtlasPersonQuerySet(models.QuerySet):
    def with_code(self, scheme: str, code: str):
        """Records that a register identifies by this code: their own code, or an identifier in their data."""
        from ..models.data import OrganizationAtlasPersonData

        code = normalize_code(code)
        rows = OrganizationAtlasPersonData.objects.using(self.db).with_code(scheme, code)
        rows = rows.filter(data_type__category__name=IDENTIFIER_CATEGORY)
        return self.filter(Q(source__iexact=scheme.strip(), code=code) | Q(pk__in=rows.values("object_id")))
