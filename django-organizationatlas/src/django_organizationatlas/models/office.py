from django.db import models
from django.utils.translation import gettext_lazy as _

from .organization import OrganizationAtlasOrganization
from .person import OrganizationAtlasPerson
from .source import OrganizationAtlasSourceBase


class OrganizationAtlasOffice(OrganizationAtlasSourceBase):
    """What one code of a source means: the role it corresponds to, and where it is held."""

    code = models.CharField(
        max_length=255,
        verbose_name=_("Code"),
        help_text=_("Code of the office in the source"),
    )
    title = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name=_("Title"),
        help_text=_("Title given by the source"),
    )
    body_type = models.CharField(
        max_length=50,
        blank=True,
        default="",
        verbose_name=_("Body type"),
        help_text=_("Kind of body given by the source, such as party or committee"),
    )
    is_main = models.BooleanField(
        default=True,
        verbose_name=_("Main role"),
        help_text=_("Whether to show these roles before the others"),
    )
    role = models.ForeignKey(
        "django_organizationatlas.OrganizationAtlasReference",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="offices",
        limit_choices_to={"category__name": "Party role"},
        verbose_name=_("Role"),
        help_text=_("Role given to everybody who holds this office. Empty while nobody has chosen it."),
    )
    organization = models.ForeignKey(
        OrganizationAtlasOrganization,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="offices",
        verbose_name=_("Organization"),
        help_text=_("Where this office is held, when the source does not say it"),
    )

    class Meta:
        verbose_name = _("Office of a source")
        verbose_name_plural = _("Offices of the sources")
        ordering = ["source", "code"]
        constraints = [
            models.UniqueConstraint(fields=["source", "code"], name="unique_office"),
        ]

    def __str__(self):
        return self.title or self.code


class OrganizationAtlasRoleDraft(OrganizationAtlasSourceBase):
    """Role that a source gives without a clear organization. It becomes a role once somebody chooses one."""

    person = models.ForeignKey(
        OrganizationAtlasPerson,
        on_delete=models.CASCADE,
        related_name="role_drafts",
        verbose_name=_("Person"),
    )
    office = models.ForeignKey(
        OrganizationAtlasOffice,
        on_delete=models.CASCADE,
        related_name="role_drafts",
        verbose_name=_("Office"),
    )
    reference = models.CharField(
        max_length=255,
        verbose_name=_("Reference"),
        help_text=_("Code of the role in the source"),
    )
    item = models.JSONField(
        default=dict,
        verbose_name=_("What the source says"),
    )

    class Meta:
        verbose_name = _("Role to complete")
        verbose_name_plural = _("Roles to complete")
        ordering = ["person", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["person", "source", "reference"], name="unique_role_draft"),
        ]

    @property
    def title(self) -> str:
        return self.item.get("title") or str(self.office)

    def __str__(self):
        return f"{self.person} → {self.title}"
