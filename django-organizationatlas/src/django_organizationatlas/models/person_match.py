"""Records of the same person, or of namesakes."""

from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from .match import OrganizationAtlasMatchBase
from .person import OrganizationAtlasPerson


class OrganizationAtlasPersonMatch(OrganizationAtlasMatchBase):
    """Whether two records describe the same person."""

    first = models.ForeignKey(
        OrganizationAtlasPerson,
        on_delete=models.CASCADE,
        related_name="matches_as_first",
        verbose_name=_("First record"),
        help_text=_("Older of the two records"),
    )
    second = models.ForeignKey(
        OrganizationAtlasPerson,
        on_delete=models.CASCADE,
        related_name="matches_as_second",
        verbose_name=_("Second record"),
        help_text=_("Newer of the two records"),
    )

    class Meta(OrganizationAtlasMatchBase.Meta):
        verbose_name = _("Person match")
        verbose_name_plural = _("Person matches")
        indexes = [
            models.Index(fields=["status"], name="oa_person_match_status"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["first", "second"], name="unique_person_match"),
            models.CheckConstraint(condition=Q(first__lt=F("second")), name="ordered_person_match"),
        ]
