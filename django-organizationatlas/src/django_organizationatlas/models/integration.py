"""Organization configuration for external integrations."""

from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _
from django_boosted import AuditMixin

from ..managers.reference import INTEGRATION_CATEGORY, INTEGRATION_FIELD_CATEGORY
from .organization import OrganizationAtlasOrganization
from .reference import OrganizationAtlasReference, OrganizationAtlasReferenceRequirement


class OrganizationAtlasOrganizationIntegration(AuditMixin, models.Model):
    """One integration enabled for one organization."""

    organization = models.ForeignKey(
        OrganizationAtlasOrganization,
        on_delete=models.CASCADE,
        related_name="integrations",
        verbose_name=_("Organization"),
        help_text=_("Organization this integration belongs to"),
    )
    integration = models.ForeignKey(
        OrganizationAtlasReference,
        on_delete=models.PROTECT,
        related_name="organization_integrations",
        limit_choices_to={"category__name": INTEGRATION_CATEGORY},
        verbose_name=_("Integration"),
        help_text=_("Integration used by the organization"),
    )
    enabled = models.BooleanField(
        default=True,
        verbose_name=_("Enabled"),
        help_text=_("Whether this integration is enabled for the organization"),
    )

    class Meta:
        verbose_name = _("Organization integration")
        verbose_name_plural = _("Organization integrations")
        ordering = ["organization", "integration__code"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "integration"],
                name="unique_organization_integration",
            ),
        ]

    def __str__(self):
        return f"{self.organization} - {self.integration.display_code}"

    def clean(self):
        super().clean()
        if self.integration_id and self.integration.category.name != INTEGRATION_CATEGORY:
            raise ValidationError(
                {"integration": _("Reference must belong to the 'Integration' category.")}
            )

    def missing_required_fields(self):
        """Required fields that still have no stored value."""
        filled = self.values.exclude(value="").values_list("field_id", flat=True)
        missing_ids = (
            self.integration.requirement_links.filter(required=True)
            .exclude(field_id__in=filled)
            .values_list("field_id", flat=True)
        )
        return OrganizationAtlasReference.objects.filter(pk__in=missing_ids)


class OrganizationAtlasOrganizationIntegrationValue(AuditMixin, models.Model):
    """Value entered by an organization for one integration field."""

    organization_integration = models.ForeignKey(
        OrganizationAtlasOrganizationIntegration,
        on_delete=models.CASCADE,
        related_name="values",
        verbose_name=_("Organization integration"),
        help_text=_("Organization integration this value belongs to"),
    )
    field = models.ForeignKey(
        OrganizationAtlasReference,
        on_delete=models.PROTECT,
        related_name="organization_integration_values",
        limit_choices_to={"category__name": INTEGRATION_FIELD_CATEGORY},
        verbose_name=_("Field"),
        help_text=_("Configuration field this value fills"),
    )
    value = models.TextField(
        verbose_name=_("Value"),
        help_text=_("Value configured by the organization"),
    )

    class Meta:
        verbose_name = _("Organization integration value")
        verbose_name_plural = _("Organization integration values")
        ordering = ["field__code"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization_integration", "field"],
                name="unique_organization_integration_field",
            ),
        ]

    def __str__(self):
        return f"{self.organization_integration} - {self.field.display_code}"

    def requirement(self):
        if not self.organization_integration_id or not self.field_id:
            return None
        return OrganizationAtlasReferenceRequirement.objects.filter(
            integration_id=self.organization_integration.integration_id,
            field_id=self.field_id,
        ).first()

    @property
    def is_secret(self):
        requirement = self.requirement()
        return bool(requirement and requirement.secret)

    def clean(self):
        super().clean()
        if self.field_id and self.field.category.name != INTEGRATION_FIELD_CATEGORY:
            raise ValidationError(
                {"field": _("Reference must belong to the 'Integration field' category.")}
            )
        if not self.organization_integration_id or not self.field_id:
            return
        if self.requirement() is None:
            raise ValidationError(
                {"field": _("This field is not required by the selected integration.")}
            )
        if not (self.value or "").strip():
            raise ValidationError({"value": _("A value is required.")})
