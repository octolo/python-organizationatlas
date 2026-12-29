from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from ..managers.party_role import BENEFICIAL_OWNER, OrganizationAtlasPartyRoleManager
from ..managers.stakeholder import STAKEHOLDER_KINDS
from .organization import OrganizationAtlasOrganization
from .person import OrganizationAtlasPerson
from .source import OrganizationAtlasSourceBase
from .temporal import TemporalValidityMixin

PARTY_MODELS = tuple(STAKEHOLDER_KINDS.values())


class OrganizationAtlasPartyRole(TemporalValidityMixin, OrganizationAtlasSourceBase):
    """Dated role of one party toward another.

    The subject is the person, legal entity, or grouping in which the role is held:
    a company, a state, an indivision. It stays empty while nobody knows it. The party is
    who holds that role. Roles are references in the Party role category.
    """

    temporal_key_fields = (
        "subject_content_type",
        "subject_object_id",
        "party_content_type",
        "party_object_id",
        "role",
        "title",
        "source",
    )

    subject_content_type = models.ForeignKey(
        ContentType,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="party_role_subjects",
        limit_choices_to=Q(app_label="django_organizationatlas", model__in=PARTY_MODELS),
        verbose_name=_("Subject type"),
        help_text=_("Type of the person, legal entity, or grouping that has this role"),
    )
    subject_object_id = models.PositiveBigIntegerField(
        null=True,
        blank=True,
        verbose_name=_("Subject ID"),
        help_text=_("ID of the subject. Leave the type and the ID empty while it is not known."),
    )
    subject = GenericForeignKey("subject_content_type", "subject_object_id")

    party_content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        related_name="party_role_parties",
        limit_choices_to=Q(app_label="django_organizationatlas", model__in=PARTY_MODELS),
        verbose_name=_("Party type"),
        help_text=_("Type of the natural person, legal entity, or grouping that holds the role"),
    )
    party_object_id = models.PositiveBigIntegerField(
        verbose_name=_("Party ID"),
        help_text=_("ID of the party"),
    )
    party = GenericForeignKey("party_content_type", "party_object_id")

    role = models.ForeignKey(
        "django_organizationatlas.OrganizationAtlasReference",
        on_delete=models.PROTECT,
        related_name="party_roles",
        limit_choices_to={"category__name": "Party role"},
        verbose_name=_("Role"),
        help_text=_("Role of the party toward the subject, for example member or representative"),
    )
    is_main = models.BooleanField(
        default=True,
        verbose_name=_("Main role"),
        help_text=_("Shown before the others. Uncheck it for a committee or a study group, for example."),
    )
    title = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name=_("Title"),
        help_text=_("Exact title given by the source, such as chair of the board or king of the Belgians"),
    )
    percentage = models.DecimalField(
        max_digits=7,
        decimal_places=4,
        null=True,
        blank=True,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name=_("Percentage"),
        help_text=_("Share of the party in the subject, from 0 to 100. Empty when the role has no quota."),
    )

    objects = OrganizationAtlasPartyRoleManager()

    class Meta:
        verbose_name = _("Party role")
        verbose_name_plural = _("Party roles")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["subject_content_type", "subject_object_id"]),
            models.Index(fields=["party_content_type", "party_object_id"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "subject_content_type",
                    "subject_object_id",
                    "party_content_type",
                    "party_object_id",
                    "role",
                    "title",
                    "source",
                ],
                condition=Q(valid_to__isnull=True),
                name="unique_open_party_role",
            ),
            models.CheckConstraint(
                condition=Q(subject_content_type__isnull=True, subject_object_id__isnull=True)
                | Q(subject_content_type__isnull=False, subject_object_id__isnull=False),
                name="party_role_whole_subject",
            ),
        ]

    @property
    def organization(self) -> OrganizationAtlasOrganization | None:
        """Subject of the role, when it is an organization."""
        return self.subject if isinstance(self.subject, OrganizationAtlasOrganization) else None

    @organization.setter
    def organization(self, value):
        self.subject = value

    @property
    def person(self) -> OrganizationAtlasPerson | None:
        """Holder of the role, when it is a person."""
        return self.party if isinstance(self.party, OrganizationAtlasPerson) else None

    @person.setter
    def person(self, value):
        self.party = value

    @property
    def kind(self) -> str:
        return "owner" if self.role.code == BENEFICIAL_OWNER else "officer"

    def clean(self):
        super().clean()
        if (self.subject_content_type_id is None) != (self.subject_object_id is None):
            raise ValidationError({"subject_object_id": _("Give both the type and the ID of the subject, or neither.")})
        self._validate_party(self.subject_content_type, "subject_content_type")
        self._validate_party(self.party_content_type, "party_content_type")
        if (
            self.subject_content_type_id
            and self.subject_content_type_id == self.party_content_type_id
            and self.subject_object_id
            and self.subject_object_id == self.party_object_id
        ):
            raise ValidationError({"party_object_id": _("A party cannot be linked to itself.")})
        if self.role_id and self.role.category.name != "Party role":
            raise ValidationError({"role": _("Reference must belong to the 'Party role' category.")})

    def _validate_single_open_record(self):
        # Two roles whose subject is not known may well be held in different places.
        if self.subject_object_id is not None:
            super()._validate_single_open_record()

    def _validate_party(self, content_type, field):
        if content_type is None:
            return
        if content_type.app_label != "django_organizationatlas" or content_type.model not in PARTY_MODELS:
            raise ValidationError({field: _("Party must be a natural person, a legal entity, or a grouping.")})

    def __str__(self):
        role_label = self.title or (self.role.code if self.role_id else "?")
        return f"{self.party} → {role_label} → {self.subject or '?'}"
