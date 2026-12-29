"""Organization data models."""

import hashlib
import json
from datetime import date
from typing import Any

from django import forms
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import IntegrityError, models, transaction
from django.db.models import Count, F, Q, Value
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Coalesce
from django.utils.translation import gettext_lazy as _
from django.utils import timezone
from django_boosted import get_current_user

from ..category_names import category_name
from ..country_codes import GLOBAL_COUNTRY_CODE
from ..managers.data import (
    OrganizationAtlasDataManager,
    OrganizationAtlasDataTypeManager,
    OrganizationAtlasOwnerDataManager,
    code_key,
)
from ..reference_codes import normalize_reference_code
from ..storage import data_file_storage, data_file_upload_to
from .organization import OrganizationAtlasOrganization
from .person import OrganizationAtlasPerson
from .reference import OrganizationAtlasReference, OrganizationAtlasReferenceCategory
from .source import OrganizationAtlasSourceBase, USER_COUNTRY_CODE
from .temporal import TemporalValidityMixin, VALIDITY_FIELDS, complete_validity_fields

VALUE_TYPE_CHOICES = [
    ("str", _("String")),
    ("int", _("Integer")),
    ("float", _("Float")),
    ("bool", _("Boolean")),
    ("date", _("Date")),
    ("json", _("JSON")),
    ("image", _("Image")),
    ("file", _("File")),
]


def reference_for_value(
    data_type: str,
    country: str,
    value: str,
    *,
    category_id=None,
):
    """Find a value reference, preferring the specified country."""
    categories = (
        Q(category_id=category_id)
        if category_id
        else Q(
            category__name=category_name(data_type),
            category__country_code__in=[country, GLOBAL_COUNTRY_CODE],
        )
    )
    return (
        OrganizationAtlasReference.objects.filter(
            categories,
            code=normalize_reference_code(value),
            default_value="",
        )
        .order_by(
            models.Case(
                models.When(category__country_code=country, then=0),
                default=1,
            ),
            "-priority",
        )
        .first()
    )


def reference_value(
    data_type: str,
    country: str,
    value: str,
    *,
    category_id=None,
) -> str:
    """Return a known reference's display code, or the unchanged value."""
    reference = reference_for_value(
        data_type,
        country,
        value,
        category_id=category_id,
    )
    return reference.display_code if reference is not None else value


class OrganizationAtlasDataType(models.Model):
    """Shared definition of a data key and the type of its value."""

    data_type = models.CharField(
        max_length=100,
        verbose_name=_("Data Type"),
        help_text=_("Type of data (e.g., denomination, siren, capital, employees)"),
    )
    value_type = models.CharField(
        max_length=10,
        verbose_name=_("Value Type"),
        choices=VALUE_TYPE_CHOICES,
        default="str",
        help_text=_("Type of the value (str, int, float, bool, date, json, image, file)"),
    )
    category = models.ForeignKey(
        "django_organizationatlas.OrganizationAtlasReferenceCategory",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="data_types",
        verbose_name=_("Reference category"),
    )

    objects = OrganizationAtlasDataTypeManager()

    class Meta:
        verbose_name = _("Data Type")
        verbose_name_plural = _("Data Types")
        ordering = ["data_type"]
        constraints = [
            models.UniqueConstraint(
                fields=["data_type", "category"],
                condition=Q(category__isnull=False),
                name="unique_datatype_category",
            ),
            models.UniqueConstraint(
                fields=["data_type"],
                condition=Q(category__isnull=True),
                name="unique_datatype_without_category",
            ),
        ]

    def __str__(self):
        return self.data_type

    def clean(self):
        super().clean()
        self._validate_category()

    def _validate_category(self):
        if not self.pk or not self.category_id:
            return
        active = OrganizationAtlasData.objects.filter(
            Q(valid_to__isnull=True) | Q(valid_to__gt=timezone.localdate()),
            data_type_id=self.pk,
        )
        if not self.category.unique:
            active = active.filter(main=True)
        if active.values("content_type_id", "object_id").annotate(total=Count("pk")).filter(total__gt=1).exists():
            raise ValidationError(
                {
                    "category": _("Resolve conflicting active data before assigning this category."),
                }
            )

    def save(self, *args, **kwargs):
        update_fields = kwargs.get("update_fields")
        if not self.pk or (update_fields is not None and not {"category", "category_id"}.intersection(update_fields)):
            return super().save(*args, **kwargs)
        with transaction.atomic(using=kwargs.get("using")):
            type(self).objects.select_for_update().get(pk=self.pk)
            if self.category_id:
                self.category = OrganizationAtlasReferenceCategory.objects.select_for_update().get(
                    pk=self.category_id,
                )
            self._validate_category()
            return super().save(*args, **kwargs)

    @classmethod
    def for_key(
        cls,
        data_type: str,
        value_type: str = "str",
        *,
        category=None,
    ):
        """Return the shared type, creating it with value_type only the first time."""
        return cls.objects.for_key(data_type, value_type, category=category)


class OrganizationAtlasData(TemporalValidityMixin, OrganizationAtlasSourceBase):
    """Dated value of any object, from various backends.

    The owner declares a ``GenericRelation`` to this model, and a proxy can narrow
    it to one kind of owner.
    """

    # Model of the only owners that a proxy accepts.
    owner_model: type[models.Model] | None = None
    temporal_key_fields = ("content_type", "object_id", "source", "country_code", "data_type")

    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name=_("Owner type"),
        help_text=_("Type of the object this data belongs to"),
    )
    object_id = models.PositiveBigIntegerField(
        verbose_name=_("Owner ID"),
        help_text=_("ID of the object this data belongs to"),
    )
    owner = GenericForeignKey("content_type", "object_id")
    data_type = models.ForeignKey(
        OrganizationAtlasDataType,
        on_delete=models.PROTECT,
        related_name="records",
        verbose_name=_("Data Type"),
        help_text=_("Shared data type. Its value type applies to every record."),
    )
    value = models.TextField(
        blank=True,
        verbose_name=_("Value"),
        help_text=_("Data value"),
    )
    file = models.FileField(
        upload_to=data_file_upload_to,
        storage=data_file_storage,
        blank=True,
        verbose_name=_("File"),
        help_text=_("File or image associated with this data."),
    )
    main = models.BooleanField(
        default=False,
        verbose_name=_("Main"),
        help_text=_("Whether this data is marked as main."),
    )
    reference = models.ManyToManyField(
        OrganizationAtlasReference,
        verbose_name=_("Reference"),
        help_text=_("Reference this data belongs to"),
        related_name="to_organizationatlasdata",
        blank=True,
    )

    class Meta:
        verbose_name = _("Data")
        verbose_name_plural = _("Data")
        indexes = [
            models.Index(fields=["content_type", "object_id", "country_code"], name="oa_data_owner_country"),
            models.Index(F("data_type"), code_key("value"), name="oa_data_type_code"),
        ]
        ordering = ["data_type__data_type", "-created_at"]

    objects = OrganizationAtlasDataManager()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.owner_model and "content_type_id" in self.__dict__ and self.content_type_id is None:
            self.content_type = ContentType.objects.get_for_model(self.owner_model)

    @property
    def organization(self):
        """Owner of the data, when it is an organization."""
        return self.owner if isinstance(self.owner, OrganizationAtlasOrganization) else None

    @organization.setter
    def organization(self, value):
        self.owner = value

    @property
    def owner_country(self) -> str:
        return getattr(self.owner, "country_code", "") or ""

    @property
    def is_current(self):
        return self.valid_to is None or self.valid_to > timezone.localdate()

    def _validate_single_open_record(self):
        if self.data_type_id and self.data_type.category_id:
            return
        super()._validate_single_open_record()

    @property
    def typed_value(self) -> Any:
        value_type = self.data_type.value_type
        if value_type in {"image", "file"}:
            return self.file
        if value_type == "str":
            return self.value
        if value_type == "int":
            return int(self.value)
        if value_type == "float":
            return float(self.value)
        if value_type == "bool":
            normalized = self.value.strip().lower()
            if normalized in {"true", "1", "yes", "on"}:
                return True
            if normalized in {"false", "0", "no", "off"}:
                return False
            raise ValueError("expected a boolean value")
        if value_type == "date":
            return date.fromisoformat(self.value)
        if value_type == "json":
            return json.loads(self.value)
        raise ValueError(f"unsupported value type: {value_type}")

    def clean(self):
        super().clean()
        self._validate_owner()
        if not self.data_type_id:
            return
        if self.data_type.value_type in {"image", "file"}:
            if not self.file:
                raise ValidationError({"file": _("A file is required.")})
            if self.value:
                raise ValidationError({"value": _("Leave value empty for files.")})
            if self.data_type.value_type == "image":
                committed = bool(getattr(self.file, "_committed", False))
                try:
                    if not _image_file_is_svg(self.file):
                        forms.ImageField().clean(self.file)
                except ValidationError as exc:
                    raise ValidationError({"file": exc.messages}) from exc
                finally:
                    if committed:
                        self.file.close()
            self._reject_duplicate_active_value()
            return
        if self.file:
            raise ValidationError({"file": _("Files require a file or image type.")})
        if not self.value:
            raise ValidationError({"value": _("A value is required.")})
        try:
            self.typed_value
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ValidationError({"value": _("Value does not match the declared data type.")}) from exc
        self._reject_duplicate_active_value()

    def _reject_duplicate_active_value(self):
        if not self.object_id or not self.data_type_id or not self.is_current:
            return
        if not self.data_type.category_id:
            return
        if self.data_type.data_type in {"apitrace", "apihistorytrace"}:
            return
        duplicates = self._active_data()
        if self.data_type.category.unique:
            for row in duplicates:
                self._check_can_close(row)
        if self.data_type.value_type in {"image", "file"}:
            digest = _file_digest(self.file)
            if digest and any(row.file and _file_digest(row.file) == digest for row in duplicates):
                raise ValidationError({"file": _("This value is already saved for the current period.")})
            return
        value = (self.value or "").strip()
        if value and duplicates.filter(value__iexact=value).exists():
            raise ValidationError({"value": _("This value is already saved for the current period.")})

    def save(self, *args, normalize_reference=True, **kwargs):
        update_fields = kwargs.get("update_fields")
        if (
            normalize_reference
            and self.data_type_id
            and self.object_id
            and isinstance(self.value, str)
            and self.data_type.value_type == "str"
            and (update_fields is None or "value" in update_fields)
        ):
            country = self.country_code
            if not country or country == USER_COUNTRY_CODE:
                country = self.owner_country
            display = reference_value(
                self.data_type.data_type,
                country,
                self.value,
                category_id=self.data_type.category_id,
            )
            if display != self.value:
                category_filter = (
                    Q(category_id=self.data_type.category_id)
                    if self.data_type.category_id
                    else Q(category__name=category_name(self.data_type.data_type))
                )
                dynamic_reference = (
                    self.pk
                    and self.reference.filter(
                        ~category_filter | Q(default_value__gt=""),
                    ).exists()
                )
                if not dynamic_reference:
                    self.value = display
        guarded_fields = {
            "content_type",
            "object_id",
            "data_type",
            "valid_to",
            "main",
            "source",
            "country_code",
            "metadata",
        }
        guarded_fields.update({"content_type_id", "data_type_id"}, VALIDITY_FIELDS)
        # The rules need the real limits of uncertain dates.
        self._normalize_validity()
        if update_fields is not None:
            kwargs["update_fields"] = update_fields = complete_validity_fields(update_fields)
        if update_fields is not None and not guarded_fields.intersection(update_fields):
            return super().save(*args, **kwargs)
        with transaction.atomic(using=kwargs.get("using")):
            candidate = self
            if update_fields is not None and self.pk:
                candidate = type(self).objects.get(pk=self.pk)
                for field in guarded_fields.intersection(update_fields):
                    setattr(candidate, field, getattr(self, field))
                candidate._stated_limits.update(self._stated_limits)
                candidate._normalize_validity()
            candidate._apply_data_rules()
            return super().save(*args, **kwargs)

    def _validate_owner(self):
        if not self.content_type_id:
            return
        if self.owner_model and self.content_type != ContentType.objects.get_for_model(self.owner_model):
            raise ValidationError(_("This data belongs to another type of object."))
        if self.object_id is not None and self._owners() is None:
            raise ValidationError(_("The owner of this data does not exist."))

    def _owners(self):
        """Return the query of the owner, or None when it does not exist."""
        model = self.content_type.model_class()
        owners = model._base_manager.filter(pk=self.object_id) if model else None
        return owners if owners is not None and owners.exists() else None

    def _apply_data_rules(self):
        if self.object_id is None or not self.data_type_id:
            return
        self._validate_owner()
        self.content_type.model_class()._base_manager.select_for_update().get(pk=self.object_id)
        datatype = OrganizationAtlasDataType.objects.select_for_update().get(
            pk=self.data_type_id,
        )
        category = None
        if datatype.category_id:
            category = OrganizationAtlasReferenceCategory.objects.select_for_update().get(
                pk=datatype.category_id,
            )
        if category is None:
            self._check_uncategorized_open_record()
            return
        self._reject_duplicate_active_value()
        if self.is_current and category.unique:
            self._close_other_active_data()
        elif self.is_current and self.main:
            self._clear_other_main_data()

    def _active_data(self):
        today = timezone.localdate()
        return (
            type(self)
            .objects.filter(
                Q(valid_to__isnull=True) | Q(valid_to__gt=today),
                content_type_id=self.content_type_id,
                object_id=self.object_id,
                data_type_id=self.data_type_id,
            )
            .exclude(pk=self.pk)
        )

    @staticmethod
    def _check_can_close(row):
        if row.valid_from and row.valid_from > timezone.localdate():
            raise ValidationError(_("Cannot close a data period before its start date."))

    def _close_other_active_data(self):
        today = timezone.localdate()
        for row in self._active_data().select_for_update():
            self._check_can_close(row)
            row.valid_to = today
            row.save(update_fields=["valid_to", "updated_at"])

    def _clear_other_main_data(self):
        for row in self._active_data().filter(main=True).select_for_update():
            row.main = False
            row.save(update_fields=["main", "updated_at"])

    def _check_uncategorized_open_record(self):
        if self.valid_to is not None:
            return
        source = self.source
        country = self.country_code
        user = get_current_user()
        if not source and user is not None and user.is_authenticated and user.pk:
            source = self._manual_source(user)
            country = country or USER_COUNTRY_CODE
        trace = (self.metadata or {}).get("trace") or ""
        duplicates = (
            type(self)
            .objects.filter(
                content_type_id=self.content_type_id,
                object_id=self.object_id,
                data_type_id=self.data_type_id,
                source=source,
                country_code=country,
                valid_to__isnull=True,
            )
            .exclude(pk=self.pk)
            .annotate(
                trace_key=Coalesce(
                    KeyTextTransform("trace", "metadata"),
                    Value(""),
                    output_field=models.TextField(),
                ),
            )
            .filter(trace_key=trace)
        )
        if duplicates.exists():
            raise IntegrityError(
                "An open data record already exists for this key.",
            )

    def __str__(self):
        return f"{self.owner} - {self.source} - {self.country_code} - {self.data_type}"

    def data_reference(self):
        if hasattr(self, "sql_data_reference"):
            return self.sql_data_reference or ""
        if not self.data_type_id:
            return ""
        categories = (
            Q(category_id=self.data_type.category_id)
            if self.data_type.category_id
            else Q(
                category__name=category_name(self.data_type.data_type),
                category__country_code__in=[
                    self.owner_country if self.country_code in ("", USER_COUNTRY_CODE) else self.country_code,
                    GLOBAL_COUNTRY_CODE,
                ],
            )
        )
        description = (
            OrganizationAtlasReference.objects.filter(
                categories,
                display_code=self.value,
            )
            .order_by(
                models.Case(
                    models.When(
                        category__country_code=(
                            self.owner_country if self.country_code in ("", USER_COUNTRY_CODE) else self.country_code
                        ),
                        then=0,
                    ),
                    default=1,
                ),
                "-priority",
            )
            .values_list("description", flat=True)
            .first()
        )
        return description or ""

    data_reference.short_description = _("Reference")
    data_reference = property(data_reference)

    @property
    def reference_description(self):
        if hasattr(self, "sql_reference_description"):
            return self.sql_reference_description
        first = self.reference.values_list("description", flat=True).first()
        return first or ""


class OrganizationAtlasOrganizationData(OrganizationAtlasData):
    """Data of organizations only."""

    owner_model = OrganizationAtlasOrganization

    class Meta:
        proxy = True
        verbose_name = _("Organization data")
        verbose_name_plural = _("Organization data")

    objects = OrganizationAtlasOwnerDataManager()


class OrganizationAtlasPersonData(OrganizationAtlasData):
    """Data of people only."""

    owner_model = OrganizationAtlasPerson

    class Meta:
        proxy = True
        verbose_name = _("Person data")
        verbose_name_plural = _("Person data")

    objects = OrganizationAtlasOwnerDataManager()

    @property
    def person(self):
        return self.owner

    @person.setter
    def person(self, value):
        self.owner = value


def _file_digest(uploaded) -> str:
    content = _uploaded_bytes(uploaded)
    if not content:
        return ""
    return hashlib.sha256(content).hexdigest()


def _open_uploaded(uploaded) -> bool:
    if getattr(uploaded, "closed", False) and hasattr(uploaded, "open"):
        uploaded.open("rb")
        return True
    return False


def _release_uploaded(uploaded, opened_here: bool, position: int) -> None:
    if hasattr(uploaded, "seek"):
        try:
            uploaded.seek(position)
        except (AttributeError, OSError, ValueError):
            pass
    # Close only stored files opened for this read. Uploads still being saved must stay readable.
    if opened_here and getattr(uploaded, "_committed", False) and hasattr(uploaded, "close"):
        uploaded.close()


def _uploaded_bytes(uploaded) -> bytes:
    opened_here = False
    position = 0
    try:
        opened_here = _open_uploaded(uploaded)
        position = uploaded.tell() if hasattr(uploaded, "tell") else 0
        content = uploaded.read() or b""
    except (AttributeError, OSError, ValueError):
        return b""
    finally:
        _release_uploaded(uploaded, opened_here, position)
    if isinstance(content, str):
        return content.encode("utf-8", errors="replace")
    return content


def _image_file_is_svg(uploaded) -> bool:
    position = 0
    try:
        _open_uploaded(uploaded)
        position = uploaded.tell() if hasattr(uploaded, "tell") else 0
        head = uploaded.read(256) or b""
    except (AttributeError, OSError, ValueError):
        return False
    finally:
        if hasattr(uploaded, "seek"):
            try:
                uploaded.seek(position)
            except (AttributeError, OSError, ValueError):
                pass
    if isinstance(head, str):
        head = head.encode("utf-8", errors="replace")
    return b"<svg" in head.lstrip()[:200].lower()
