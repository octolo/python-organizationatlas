"""Organization models with international and country-specific data."""

import re
import uuid

from django.contrib.contenttypes.fields import GenericRelation
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _
from namedid.fields import NamedIDField

from ..category_names import category_name
from ..country_codes import GLOBAL_COUNTRY_CODE
from ..domain import email_domain, normalize_domain, website_domain
from ..fields import ProtectedGenericRelation, RichTextField
from ..managers.organization import OrganizationAtlasOrganizationManager
from ..managers.reference import ACCESS_OPTION_CATEGORY
from ..reference_codes import normalize_reference_code
from .source import OrganizationAtlasSourceBase


def _rule_reference_filters(category: str, code: str) -> dict:
    """Split ``fr/DECISIONS`` into a country and a category name."""
    raw = (category or "").strip()
    country_code, separator, name = raw.partition("/")
    if not separator:
        name = raw
        country_code = ""
    filters = {
        "code": normalize_reference_code(code or ""),
        "category__name": category_name(name.strip()),
    }
    if country_code.strip():
        filters["category__country_code__iexact"] = country_code.strip()
    else:
        filters["category__country_code"] = GLOBAL_COUNTRY_CODE
    return filters


def organization_abbreviation(denomination: str, *, max_length: int = 32) -> str:
    """Uppercase first letter of each word of at least two letters, after punctuation is removed."""
    cleaned = re.sub(r"[^\w\s]", "", denomination or "", flags=re.UNICODE)
    cleaned = cleaned.replace("_", "")
    words = [word for word in cleaned.split() if len(word) >= 2]
    return "".join(word[0] for word in words).upper()[:max_length]


ORGANIZATIONATLAS_FIELDS_ORGANIZATION = [
    "denomination",
    "short_denomination",
    "abbreviation",
    "code",
    "named_id",
    "organization_type",
    "website",
    "resume",
]


class OrganizationAtlasOrganization(OrganizationAtlasSourceBase):
    """Organization model - parent model for organization data, documents, and events."""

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
        related_name="linked_organizations",
        verbose_name=_("Same as"),
        help_text=_("First record of the same organization, computed from the confirmed matches"),
    )
    denomination = models.CharField(
        max_length=255,
        verbose_name=_("Denomination"),
        help_text=_("Organization denomination"),
    )
    short_denomination = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name=_("Short denomination"),
        help_text=_("Short organization denomination"),
    )
    abbreviation = models.CharField(
        max_length=32,
        blank=True,
        default="",
        verbose_name=_("Abbreviation"),
        help_text=_("Generated from the denomination when left empty. You can replace it."),
    )
    code = models.CharField(
        max_length=255,
        verbose_name=_("Code"),
        help_text=_("Organization code"),
    )
    is_duplicate = models.BooleanField(
        default=False,
        editable=False,
        verbose_name=_("Duplicate"),
        help_text=_("Created as a separate copy of an organization."),
    )
    named_id = NamedIDField(
        source_fields=["truncate_denomination", "code"],
        max_length=40,
        verbose_name=_("Named ID"),
        help_text=_("Named ID"),
    )
    organization_type = models.ForeignKey(
        "django_organizationatlas.OrganizationAtlasReference",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="organizations",
        limit_choices_to={"category__name": "Organization type"},
        verbose_name=_("Organization Type"),
        help_text=_("Functional classification of the legal entity"),
    )
    website = models.URLField(
        blank=True,
        default="",
        verbose_name=_("Website"),
        help_text=_("Organization website"),
    )
    resume = RichTextField(
        blank=True,
        null=True,
        verbose_name=_("Resume"),
        help_text=_("Organization resume"),
    )
    involved_access = models.ManyToManyField(
        "django_organizationatlas.OrganizationAtlasReference",
        blank=True,
        related_name="organizations_involved_access",
        limit_choices_to={"category__name": ACCESS_OPTION_CATEGORY},
        verbose_name=_("Involved access"),
        help_text=_("Authentication options required for involved or guest access. Empty means login is enough."),
    )
    manager_access = models.ManyToManyField(
        "django_organizationatlas.OrganizationAtlasReference",
        blank=True,
        related_name="organizations_manager_access",
        limit_choices_to={"category__name": ACCESS_OPTION_CATEGORY},
        verbose_name=_("Manager access"),
        help_text=_("Authentication options required for administrators and managers. Empty means login is enough."),
    )
    to_organizationatlasdata = ProtectedGenericRelation(
        "django_organizationatlas.OrganizationAtlasData",
        related_query_name="organization",
    )
    party_roles = ProtectedGenericRelation(
        "django_organizationatlas.OrganizationAtlasPartyRole",
        content_type_field="subject_content_type",
        object_id_field="subject_object_id",
        related_query_name="organization",
    )
    held_roles = ProtectedGenericRelation(
        "django_organizationatlas.OrganizationAtlasPartyRole",
        content_type_field="party_content_type",
        object_id_field="party_object_id",
        related_query_name="party_organization",
    )
    stakeholder_relations_as_holder = GenericRelation(
        "django_organizationatlas.OrganizationAtlasStakeholderRelation",
        related_query_name="holder_organization",
    )

    objects: OrganizationAtlasOrganizationManager = OrganizationAtlasOrganizationManager()

    class Meta:
        verbose_name = _("Organization")
        verbose_name_plural = _("Organizations")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["-created_at"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["country_code", "code"],
                condition=models.Q(is_duplicate=False),
                name="unique_organization_country_code",
            ),
        ]

    def __str__(self):
        return f"{self.denomination} - {self.code}"

    def records(self):
        """Every record of this organization, itself included."""
        root = self.same_as_id or self.pk
        return OrganizationAtlasOrganization.objects.filter(models.Q(pk=root) | models.Q(same_as=root))

    @property
    def pref_denomination(self):
        return self.short_denomination or self.denomination

    @property
    def truncate_denomination(self):
        """Short name when set, otherwise the denomination, cut to fit in named_id."""
        name = self.short_denomination or self.denomination or ""
        code = self.code or ""
        field = self._meta.get_field("named_id")
        reserved = len(code) + (len(field.separator) if code else 0)
        limit = max(field.max_length - reserved, 0)
        return name[:limit]

    @property
    def headquarters_address(self):
        return (
            self.to_organizationatlasaddress.organization_owned()
            .filter(
                is_headquarters=True,
                valid_to__isnull=True,
            )
            .first()
        )

    def access_options(self, audience: str):
        """Return the access options configured for involved or manager access."""
        if audience == "involved":
            return self.involved_access.all()
        if audience == "manager":
            return self.manager_access.all()
        raise ValueError("audience must be 'involved' or 'manager'")

    def domain_values(self) -> list[str]:
        """Current organization domains, or the website domain when none are stored."""
        from ..domain import DOMAIN_DATA_TYPE
        from .data import OrganizationAtlasData

        stored = []
        seen = set()
        rows = (
            OrganizationAtlasData.objects.active()
            .filter(organization=self, data_type__data_type=DOMAIN_DATA_TYPE)
            .order_by("-main", "-created_at", "-pk")
            .values_list("value", flat=True)
        )
        for value in rows:
            domain = normalize_domain(value)
            if domain and domain not in seen:
                stored.append(domain)
                seen.add(domain)
        if stored:
            return stored
        fallback = website_domain(self.website)
        return [fallback] if fallback else []

    def email_matches_domain(self, email: str) -> bool:
        """Whether the email belongs to one of the organization domains."""
        domain = email_domain(email)
        return bool(domain) and domain in self.domain_values()

    def rule_value(self, category: str, code: str) -> str:
        """Current value of an organization rule, or the reference default when none is set."""
        from .data import OrganizationAtlasData
        from .reference import OrganizationAtlasReference

        reference = (
            OrganizationAtlasReference.objects.filter(
                **_rule_reference_filters(category, code),
            )
            .order_by("-priority")
            .first()
        )
        if reference is None:
            return ""
        current = (
            OrganizationAtlasData.objects.active()
            .filter(organization=self, reference=reference)
            .order_by("-created_at", "-pk")
            .values_list("value", flat=True)
            .first()
        )
        value = (current or "").strip()
        if value:
            return value
        return reference.default_value

    def save(self, *args, **kwargs):
        abbreviation = (self.abbreviation or "").strip().upper()
        if not abbreviation:
            abbreviation = organization_abbreviation(self.denomination)
        if abbreviation != (self.abbreviation or ""):
            self.abbreviation = abbreviation
            update_fields = kwargs.get("update_fields")
            if update_fields is not None:
                kwargs["update_fields"] = list(dict.fromkeys([*update_fields, "abbreviation"]))
        super().save(*args, **kwargs)

    def clean(self):
        if self.organization_type_id and self.organization_type.category.name != "Organization type":
            raise ValidationError(
                {"organization_type": _("Reference must belong to the 'organization_type' category.")}
            )

    def enrich(self) -> bool:
        from ..helpers import fetch_organization_for_refresh, refresh_organization

        if not self.code or not self.source:
            return False
        virtual = fetch_organization_for_refresh(self.code, self.source)
        has_result = getattr(virtual, "denomination", None) or getattr(
            virtual,
            "reference",
            None,
        )
        if virtual is None or not has_result:
            return False
        refresh_organization(self, virtual)
        return True
