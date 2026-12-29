"""Addresses attached to an organization or to one of its persons."""

from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _
from django_geoaddress.fields import GeoaddressField

from .organization import OrganizationAtlasOrganization
from .person import OrganizationAtlasPerson
from .source import OrganizationAtlasSourceBase
from .temporal import TemporalValidityMixin

ADDRESS_OWNER_MODELS = ("organizationatlasorganization", "organizationatlasperson")
ORGANIZATION_OWNED = Q(content_type__isnull=True) | Q(
    content_type__app_label="django_organizationatlas",
    content_type__model="organizationatlasorganization",
)


class OrganizationAtlasAddressQuerySet(models.QuerySet):
    def organization_owned(self):
        return self.filter(ORGANIZATION_OWNED)

    def person_owned(self):
        return self.filter(
            content_type__app_label="django_organizationatlas",
            content_type__model="organizationatlasperson",
        )

    def headquarters(self):
        """Headquarters that each source gives: ``is_headquarters`` only marks the preferred one."""
        return self.filter(Q(is_headquarters=True) | Q(metadata__provider_headquarters=True))


class OrganizationAtlasAddress(TemporalValidityMixin, OrganizationAtlasSourceBase):
    """Address of an organization, or of a person attached to that organization."""

    organization = models.ForeignKey(
        OrganizationAtlasOrganization,
        on_delete=models.PROTECT,
        related_name="to_organizationatlasaddress",
        verbose_name=_("Organization"),
        help_text=_("Organization this address belongs to"),
    )
    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        limit_choices_to=Q(app_label="django_organizationatlas", model__in=ADDRESS_OWNER_MODELS),
        verbose_name=_("Owner type"),
        help_text=_("Organization or person this address belongs to"),
    )
    object_id = models.PositiveBigIntegerField(
        null=True,
        blank=True,
        verbose_name=_("Owner ID"),
        help_text=_("ID of the organization or person this address belongs to"),
    )
    owner = GenericForeignKey("content_type", "object_id")
    address = GeoaddressField(
        verbose_name=_("Address"),
        help_text=_("Organization or person address"),
    )
    is_headquarters = models.BooleanField(
        default=False,
        verbose_name=_("Is headquarters"),
        help_text=_("Whether this address is the organization's headquarters"),
    )

    objects = OrganizationAtlasAddressQuerySet.as_manager()

    class Meta:
        verbose_name = _("Address")
        verbose_name_plural = _("Addresses")
        indexes = [
            models.Index(fields=["organization", "address"]),
            models.Index(fields=["organization", "is_headquarters"]),
            models.Index(fields=["content_type", "object_id"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["organization"],
                condition=Q(is_headquarters=True, valid_to__isnull=True),
                name="unique_open_headquarters_address",
            ),
        ]
        ordering = ["-is_headquarters", "-created_at"]

    def save(self, *args, **kwargs):
        self._assign_owner()
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        self._assign_owner()
        owner = self.owner
        if isinstance(owner, OrganizationAtlasPerson):
            if self.organization_id and not owner.roles.filter(organization=self.organization_id).exists():
                raise ValidationError({"organization": _("The person has no role in this organization.")})
            if self.is_headquarters:
                raise ValidationError({"is_headquarters": _("A person address is not a headquarters.")})
            self._validate_single_open_person_address()
            return
        if owner is not None and not isinstance(owner, OrganizationAtlasOrganization):
            raise ValidationError({"owner": _("Address owner must be an organization or a person.")})
        if (
            isinstance(owner, OrganizationAtlasOrganization)
            and self.organization_id
            and owner.pk != self.organization_id
        ):
            raise ValidationError({"owner": _("Address owner must be this organization.")})

    def _assign_owner(self):
        owner = self.owner
        if isinstance(owner, OrganizationAtlasPerson):
            self.is_headquarters = False
            if not self.organization_id:
                organizations = set(owner.roles.of_people().values_list("subject_object_id", flat=True))
                if len(organizations) == 1:
                    self.organization_id = organizations.pop()
            return
        if self.organization_id and (self.content_type_id is None or self.object_id is None):
            self.content_type = ContentType.objects.get_for_model(OrganizationAtlasOrganization)
            self.object_id = self.organization_id

    def _validate_single_open_person_address(self):
        if self.valid_to is not None or not self.content_type_id or not self.object_id:
            return
        open_rows = type(self).objects.filter(
            content_type_id=self.content_type_id,
            object_id=self.object_id,
            organization_id=self.organization_id,
            valid_to__isnull=True,
        )
        if self.pk:
            open_rows = open_rows.exclude(pk=self.pk)
        if open_rows.exists():
            raise ValidationError(
                _(
                    "An open record already exists for this key. Close it "
                    "(set 'Valid to') before inserting a new version."
                )
            )

    def __str__(self):
        holder = self.owner or self.organization
        return f"{holder} - {self.address}"
