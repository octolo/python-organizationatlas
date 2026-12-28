"""Codes that identify an organization in registers."""

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from ..organization_codes import normalize_organization_code
from .organization import OrganizationAtlasOrganization
from .source import OrganizationAtlasSourceBase
from .temporal import TemporalValidityMixin


class OrganizationAtlasCode(TemporalValidityMixin, OrganizationAtlasSourceBase):
    """One code of an organization in one register, according to one source.

    The main row is a copy of ``organization.code``, kept in step by
    ``OrganizationAtlasOrganization.save()``.
    """

    temporal_key_fields = ("organization", "source", "scheme", "code")

    # The main row exists for every organization: PROTECT would forbid any deletion.
    organization = models.ForeignKey(
        OrganizationAtlasOrganization,
        on_delete=models.CASCADE,
        related_name="codes",
        verbose_name=_("Organization"),
        help_text=_("Organization identified by this code"),
    )
    scheme = models.SlugField(
        max_length=50,
        db_index=False,
        verbose_name=_("Scheme"),
        help_text=_("Register or identifier system, such as siren, lei, cik or wikidata"),
    )
    code = models.CharField(
        max_length=255,
        verbose_name=_("Code"),
        help_text=_("Code as the register writes it, without spaces"),
    )
    is_main = models.BooleanField(
        default=False,
        editable=False,
        verbose_name=_("Main code"),
        help_text=_("Copy of the organization's own code"),
    )

    class Meta:
        verbose_name = _("Code")
        verbose_name_plural = _("Codes")
        ordering = ["scheme", "code", "pk"]
        indexes = [
            models.Index(fields=["scheme", "code"], name="oa_code_scheme_code"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["organization"],
                condition=Q(is_main=True),
                name="unique_main_organization_code",
            ),
            models.UniqueConstraint(
                fields=["organization", "source", "scheme", "code"],
                condition=Q(is_main=False, valid_to__isnull=True),
                name="unique_open_organization_code",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.scheme}: {self.code}"

    def _normalize(self) -> None:
        self.scheme = (self.scheme or "").strip().lower()
        self.code = normalize_organization_code(self.code)

    def _temporal_key(self) -> dict:
        return {**super()._temporal_key(), "is_main": False}

    def clean(self) -> None:
        self._normalize()
        super().clean()

    def save(self, *args, **kwargs) -> None:
        self._normalize()
        super().save(*args, **kwargs)
