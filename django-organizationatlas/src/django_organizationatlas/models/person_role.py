from django.db import models
from django.utils.translation import gettext_lazy as _

from ..managers.person import OrganizationAtlasPersonRoleManager
from .organization import OrganizationAtlasOrganization
from .person import OrganizationAtlasPerson
from .source import OrganizationAtlasSourceBase
from .temporal import TemporalValidityMixin


class OrganizationAtlasPersonRole(TemporalValidityMixin, OrganizationAtlasSourceBase):
    """What a person does in an organization over a period, according to one source."""

    person = models.ForeignKey(
        OrganizationAtlasPerson,
        on_delete=models.CASCADE,
        related_name="roles",
        verbose_name=_("Person"),
        help_text=_("Person who holds this role"),
    )
    organization = models.ForeignKey(
        OrganizationAtlasOrganization,
        on_delete=models.PROTECT,
        related_name="person_roles",
        verbose_name=_("Organization"),
        help_text=_("Organization in which the role is held"),
    )
    officer_or_owner = models.CharField(
        max_length=100,
        verbose_name=_("Person Type"),
        help_text=_("Type of person (officer, owner)"),
        choices=[
            ("officer", _("Officer")),
            ("owner", _("Ultimate Beneficial Owner")),
        ],
    )
    role = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name=_("Role"),
        help_text=_("Office held, such as chair, director or manager"),
    )

    objects = OrganizationAtlasPersonRoleManager()

    class Meta:
        verbose_name = _("Person role")
        verbose_name_plural = _("Person roles")
        indexes = [
            models.Index(fields=["organization", "officer_or_owner"], name="oa_person_role_kind"),
        ]
        ordering = ["officer_or_owner", "-created_at"]

    def __str__(self) -> str:
        return f"{self.organization.denomination} — {self.officer_or_owner} — {self.person.full_name}"
