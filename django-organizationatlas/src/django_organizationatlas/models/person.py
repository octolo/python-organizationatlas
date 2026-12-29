import uuid

from django.contrib.contenttypes.fields import GenericRelation
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.db.models.functions import Upper
from django.utils.translation import gettext_lazy as _

from ..fields import OwnedRelation
from ..managers.data import normalize_code
from ..managers.person import OrganizationAtlasPersonQuerySet
from ..partial_dates import DatePrecision, PartialDate
from .source import OrganizationAtlasSourceBase

GENDER_CATEGORIES = ("Gender", "Gender disclosure")
PERSON_KINDS = (
    ("natural", _("Natural person")),
    ("legal", _("Legal entity")),
)
BIRTH_PRECISIONS = [
    (precision.value, precision.label)
    for precision in (
        DatePrecision.DAY,
        DatePrecision.MONTH,
        DatePrecision.YEAR,
        DatePrecision.DECADE,
        DatePrecision.CENTURY,
    )
]
# These fields and data types tell namesakes apart. Leave them out of any public output.
ORGANIZATIONATLAS_FIELDS_PERSON_PRIVATE = [
    "gender",
    "birth_date",
    "birth_date_precision",
    "death_date",
    "death_date_precision",
]
BIRTH_PLACE_DATA_TYPE = "birth_place"
ORGANIZATIONATLAS_DATA_TYPES_PERSON_PRIVATE = [BIRTH_PLACE_DATA_TYPE]

_DATES = ("birth", "death")
_DATE_FIELDS = frozenset(f"{name}_date{end}" for name in _DATES for end in ("", "_precision"))


class OrganizationAtlasPerson(OrganizationAtlasSourceBase):
    """Natural person or legal entity, as one source describes it.

    A person exists on its own: ``roles`` say what it does in each organization.
    Two records of the same person stay separate rows, linked by ``same_as``.
    """

    uuid = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
        verbose_name=_("UUID"),
        help_text=_("Stable public identifier"),
    )
    same_as = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        editable=False,
        on_delete=models.SET_NULL,
        related_name="linked_persons",
        verbose_name=_("Same as"),
        help_text=_("First record of the same person, computed from the confirmed matches"),
    )
    code = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name=_("Code"),
        help_text=_("Code of the person in the source of this record. Codes of other registers are data."),
    )
    person_kind = models.CharField(
        max_length=20,
        default="natural",
        verbose_name=_("Type"),
        help_text=_("Natural person or legal entity"),
        choices=PERSON_KINDS,
    )
    denomination = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name=_("Denomination"),
        help_text=_("Name of the legal entity"),
    )

    # Identity
    usual_name = models.CharField(
        max_length=300,
        blank=True,
        default="",
        verbose_name=_("Usual name"),
        help_text=_("Full name to show, when it is not the first name followed by the last name"),
    )
    first_name = models.CharField(
        max_length=150,
        blank=True,
        default="",
        verbose_name=_("First Name"),
        help_text=_("First name of the person"),
    )
    last_name = models.CharField(
        max_length=150,
        blank=True,
        default="",
        verbose_name=_("Last Name"),
        help_text=_("Last name of the person"),
    )
    birth_date = models.DateField(
        null=True,
        blank=True,
        verbose_name=_("Birth Date"),
        help_text=_("Birth date of the person, or first day of the period it lies in"),
    )
    birth_date_precision = models.CharField(
        max_length=20,
        choices=BIRTH_PRECISIONS,
        blank=True,
        default="",
        verbose_name=_("Birth date precision"),
        help_text=_("How precisely the birth date is known. Empty means an exact day."),
    )
    death_date = models.DateField(
        null=True,
        blank=True,
        verbose_name=_("Death date"),
        help_text=_("Death date of the person, or first day of the period it lies in"),
    )
    death_date_precision = models.CharField(
        max_length=20,
        choices=BIRTH_PRECISIONS,
        blank=True,
        default="",
        verbose_name=_("Death date precision"),
        help_text=_("How precisely the death date is known. Empty means an exact day."),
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
    roles = OwnedRelation(
        "django_organizationatlas.OrganizationAtlasPartyRole",
        content_type_field="party_content_type",
        object_id_field="party_object_id",
        related_query_name="person",
    )
    party_roles = OwnedRelation(
        "django_organizationatlas.OrganizationAtlasPartyRole",
        content_type_field="subject_content_type",
        object_id_field="subject_object_id",
        related_query_name="subject_person",
    )
    stakeholder_relations = GenericRelation(
        "django_organizationatlas.OrganizationAtlasStakeholderRelation",
        related_query_name="person",
    )
    addresses = GenericRelation(
        "django_organizationatlas.OrganizationAtlasAddress",
        related_query_name="person_owner",
    )

    objects = OrganizationAtlasPersonQuerySet.as_manager()

    class Meta:
        verbose_name = _("Person")
        verbose_name_plural = _("Persons")
        indexes = [
            models.Index(fields=["last_name", "first_name"], name="oa_person_name"),
            models.Index(Upper("last_name"), Upper("first_name"), name="oa_person_upper_name"),
            models.Index(Upper("usual_name"), name="oa_person_upper_usual_name"),
            models.Index(fields=["code"], name="oa_person_code"),
        ]
        ordering = ["last_name", "first_name", "denomination", "pk"]

    def clean(self):
        super().clean()
        # A form submits each date along with its precision.
        self._stated_dates.update(_DATES)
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
        return self.usual_name or f"{self.first_name} {self.last_name}".strip() or "—"

    @property
    def birth(self) -> PartialDate:
        """Birth date with its precision."""
        return _partial(self.birth_date, self.birth_date_precision)

    @birth.setter
    def birth(self, value: PartialDate) -> None:
        self.birth_date, self.birth_date_precision = _stored(value)
        self._stated_dates.add("birth")

    @property
    def death(self) -> PartialDate:
        """Death date with its precision."""
        return _partial(self.death_date, self.death_date_precision)

    @death.setter
    def death(self, value: PartialDate) -> None:
        self.death_date, self.death_date_precision = _stored(value)
        self._stated_dates.add("death")

    def records(self):
        """Every record of this person, itself included."""
        root = self.same_as_id or self.pk
        return OrganizationAtlasPerson.objects.filter(Q(pk=root) | Q(same_as=root))

    def save(self, *args, **kwargs):
        if "code" not in self.get_deferred_fields():
            self.code = normalize_code(self.code)
        update_fields = kwargs.get("update_fields")
        for name in _DATES:
            names = [f"{name}_date", f"{name}_date_precision"]
            self._complete_date(name, *names)
            if update_fields is not None and not set(names).isdisjoint(update_fields):
                # A date is always stored along with its precision.
                kwargs["update_fields"] = update_fields = list(dict.fromkeys([*update_fields, *names]))
        super().save(*args, **kwargs)
        self._remember_dates()

    @classmethod
    def from_db(cls, db, field_names, values, **kwargs):
        instance = super().from_db(db, field_names, values, **kwargs)
        instance._remember_dates()
        return instance

    def refresh_from_db(self, using=None, fields=None, **kwargs):
        super().refresh_from_db(using, fields, **kwargs)
        self._remember_dates(fields)

    @property
    def _stated_dates(self) -> set[str]:
        """Dates given along with their precision since the record was loaded."""
        return self.__dict__.setdefault("_stated_date_names", set())

    def state_precision(self, field: str) -> None:
        """Say that a date is given along with its precision."""
        self._stated_dates.add(field.removesuffix("_date"))

    def _remember_dates(self, fields=None) -> None:
        """Remember the stored dates, to notice code that changes a date without its precision."""
        loaded = self.__dict__.setdefault("_loaded_dates", {})
        for name in _DATE_FIELDS if fields is None else _DATE_FIELDS.intersection(fields):
            if name in self.__dict__:
                loaded[name] = self.__dict__[name]
        if fields is None:
            self._stated_dates.clear()

    def _complete_date(self, name: str, date_name: str, precision_name: str) -> None:
        loaded = self.__dict__.get("_loaded_dates", {})
        changed = {
            field
            for field in (date_name, precision_name)
            if field in self.__dict__ and (field not in loaded or self.__dict__[field] != loaded[field])
        }
        if not changed and self.get_deferred_fields().intersection((date_name, precision_name)):
            return
        precision = getattr(self, precision_name)
        if changed == {date_name} and date_name in loaded and name not in self._stated_dates:
            # Code that knows nothing of precisions gave an exact day.
            precision = ""
        setattr(self, name, _partial(getattr(self, date_name), precision))

    def __str__(self):
        return self.full_name


def _partial(value, precision: str) -> PartialDate:
    day = models.DateField().to_python(value)
    if day is None:
        return PartialDate.unknown()
    return PartialDate.of(day, precision or DatePrecision.DAY)


def _stored(value: PartialDate) -> tuple:
    if value.earliest is None:
        return None, ""
    return value.earliest, "" if value.precision == DatePrecision.DAY else str(value.precision)
