"""Records of the same organization."""

from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from .match import OrganizationAtlasMatchBase
from .organization import OrganizationAtlasOrganization


class OrganizationAtlasOrganizationMatch(OrganizationAtlasMatchBase):
    """Whether two records describe the same organization."""

    first = models.ForeignKey(
        OrganizationAtlasOrganization,
        on_delete=models.CASCADE,
        related_name="matches_as_first",
        verbose_name=_("First record"),
        help_text=_("Older of the two records"),
    )
    second = models.ForeignKey(
        OrganizationAtlasOrganization,
        on_delete=models.CASCADE,
        related_name="matches_as_second",
        verbose_name=_("Second record"),
        help_text=_("Newer of the two records"),
    )

    class Meta(OrganizationAtlasMatchBase.Meta):
        verbose_name = _("Organization match")
        verbose_name_plural = _("Organization matches")
        indexes = [
            models.Index(fields=["status"], name="oa_organization_match_status"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["first", "second"], name="unique_organization_match"),
            models.CheckConstraint(condition=Q(first__lt=F("second")), name="ordered_organization_match"),
        ]
