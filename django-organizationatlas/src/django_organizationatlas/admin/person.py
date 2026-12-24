from django.contrib import admin
from django.utils.html import escape
from django.utils.translation import gettext_lazy as _
from django_boosted import AdminBoostModel
from django_boosted.admin.format import format_with_help_text

from .history import with_history

from .address import OrganizationAtlasPersonAddressInline
from .party import OrganizationAtlasPartyRoleInline
from ..forms.person import OrganizationAtlasPersonForm
from ..models.person import GENDER_CATEGORIES, OrganizationAtlasPerson
from ..models.reference import OrganizationAtlasReference
from ..models.source import ORGANIZATIONATLAS_FIELDS_AUDIT
from ..models.temporal import ORGANIZATIONATLAS_FIELDS_TEMPORAL


class GenderListFilter(admin.SimpleListFilter):
    title = _("Gender")
    parameter_name = "gender"

    def lookups(self, request, model_admin):
        references = OrganizationAtlasReference.objects.filter(
            category__name__in=GENDER_CATEGORIES,
        ).order_by("category__name", "-priority", "display_code")
        choices = [(str(reference.pk), reference.description or reference.display_code) for reference in references]
        choices.append(("-", "-"))
        return choices

    def queryset(self, request, queryset):
        value = self.value()
        if value == "-":
            return queryset.filter(gender__isnull=True)
        if value:
            return queryset.filter(gender_id=value)
        return queryset


def _birth_date_label(obj):
    if obj is None or not getattr(obj, "pk", None):
        return "-"
    if obj.birth_date:
        return obj.birth_date
    recorded = (obj.metadata or {}).get("birth_date")
    return recorded or "-"


class OrganizationAtlasPersonInline(admin.TabularInline):
    model = OrganizationAtlasPerson
    form = OrganizationAtlasPersonForm
    show_change_link = True
    extra = 1
    fields = [
        "person_kind",
        "officer_or_owner",
        "role",
        *ORGANIZATIONATLAS_FIELDS_TEMPORAL,
        "denomination",
        "gender",
        "birth_date_label",
        "full_name",
        "created_at",
    ]
    readonly_fields = ["birth_date_label", "full_name", "created_at"]

    @admin.display(description=_("Birth date"))
    def birth_date_label(self, obj):
        return _birth_date_label(obj)


@admin.register(OrganizationAtlasPerson)
class OrganizationAtlasPersonAdmin(with_history(AdminBoostModel)):
    form = OrganizationAtlasPersonForm
    list_display = [
        "person_display",
        "organization_display",
        "birth_date_label",
        "valid_from",
        "valid_to",
        "created_at",
    ]
    list_display_links = ["person_display"]
    list_filter = [
        "source",
        "country_code",
        "person_kind",
        "officer_or_owner",
        GenderListFilter,
        "valid_from",
        "created_at",
    ]
    search_fields = ["organization__denomination", "denomination", "role", "first_name", "last_name", "source"]
    readonly_fields = [*ORGANIZATIONATLAS_FIELDS_AUDIT, "source_label", "birth_date_label"]
    raw_id_fields = ["organization"]
    inlines = [OrganizationAtlasPersonAddressInline, OrganizationAtlasPartyRoleInline]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("organization")

    def change_fieldsets(self):
        self.add_to_fieldset(
            _("Person"),
            [
                "organization",
                "source_label",
                "person_kind",
                "officer_or_owner",
                "denomination",
                "first_name",
                "last_name",
                "role",
                "gender",
                "birth_date",
                "birth_date_label",
                *ORGANIZATIONATLAS_FIELDS_TEMPORAL,
            ],
        )
        self.add_to_fieldset(
            _("Metadata"),
            ["metadata", *ORGANIZATIONATLAS_FIELDS_AUDIT],
            classes=("collapse",),
        )

    @admin.display(description=_("Person"), ordering="last_name")
    def person_display(self, obj):
        return format_with_help_text(escape(obj.full_name), obj.role)

    @admin.display(description=_("Organization"), ordering="organization__denomination")
    def organization_display(self, obj):
        organization = obj.organization.denomination if obj.organization_id else ""
        return format_with_help_text(escape(organization), obj.source_label())

    @admin.display(description=_("Birth date"))
    def birth_date_label(self, obj):
        return _birth_date_label(obj)
