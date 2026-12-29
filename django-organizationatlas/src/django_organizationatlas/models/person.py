from django.contrib.contenttypes.fields import GenericRelation
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from ..fields import OwnedRelation
from .organization import OrganizationAtlasOrganization
from .source import OrganizationAtlasSourceBase
from .temporal import TemporalValidityMixin

GENDER_CATEGORIES = ("Gender", "Gender disclosure")
PERSON_KINDS = (
    ("natural", _("Natural person")),
    ("legal", _("Legal entity")),
)


class OrganizationAtlasPerson(TemporalValidityMixin, OrganizationAtlasSourceBase):
    """Natural persons and legal entities attached to an organization."""

    organization = models.ForeignKey(
        OrganizationAtlasOrganization,
        on_delete=models.PROTECT,
        related_name="to_organizationatlasperson",
        verbose_name=_("Organization"),
        help_text=_("Organization this person belongs to"),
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
    person_kind = models.CharField(
        max_length=20,
        default="natural",
        verbose_name=_("Type"),
        help_text=_("Natural person or legal entity"),
        choices=PERSON_KINDS,
    )
    role = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name=_("Role"),
        help_text=_("Office held, such as chair, director or manager"),
    )
    denomination = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name=_("Denomination"),
        help_text=_("Name of the legal entity"),
    )

    # Identity
    first_name = models.CharField(
        max_length=100,
        blank=True,
        default="",
        verbose_name=_("First Name"),
        help_text=_("First name of the person"),
    )
    last_name = models.CharField(
        max_length=100,
        blank=True,
        default="",
        verbose_name=_("Last Name"),
        help_text=_("Last name of the person"),
    )
    birth_date = models.DateField(
        null=True,
        blank=True,
        verbose_name=_("Birth Date"),
        help_text=_("Birth date of the person"),
    )
    gender = models.ForeignKey(
        "django_organizationatlas.OrganizationAtlasReference",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="persons",
        limit_choices_to=Q(category__name__in=GENDER_CATEGORIES),
        verbose_name=_("Gender"),
        help_text=_("Gender of the natural person."),
    )
    data = OwnedRelation(
        "django_organizationatlas.OrganizationAtlasData",
        related_query_name="person",
    )
    stakeholder_relations = GenericRelation(
        "django_organizationatlas.OrganizationAtlasStakeholderRelation",
        related_query_name="person",
    )
    addresses = GenericRelation(
        "django_organizationatlas.OrganizationAtlasAddress",
        related_query_name="person_owner",
    )

    class Meta:
        verbose_name = _("Person")
        verbose_name_plural = _("Persons")
        indexes = [
            models.Index(fields=["organization", "officer_or_owner"]),
        ]
        ordering = ["officer_or_owner", "-created_at"]

    def clean(self):
        super().clean()
        errors = {}
        if self.person_kind == "legal":
            if not self.denomination.strip():
                errors["denomination"] = _("A legal entity needs a denomination.")
            if self.gender_id:
                errors["gender"] = _("Gender applies to a natural person.")
        elif self.gender_id and self.gender.category.name not in GENDER_CATEGORIES:
            errors["gender"] = _("Reference must belong to a gender category.")
        if errors:
            raise ValidationError(errors)

    @property
    def full_name(self):
        if self.person_kind == "legal":
            return self.denomination.strip() or "—"
        return f"{self.first_name} {self.last_name}".strip() or "—"

    def __str__(self):
        return f"{self.organization.denomination} — {self.officer_or_owner} — {self.full_name}"
