from django.contrib import admin, messages
from django.contrib.contenttypes.admin import GenericTabularInline
from django.core.exceptions import PermissionDenied
from django.db.models import F
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext_lazy as _
from django_boosted import AdminBoostModel

from .history import with_history

from .address import OrganizationAtlasPersonAddressInline
from .data import OrganizationAtlasDataInline
from .party import LargeInlineMixin, OrganizationAtlasPartyRoleInline
from ..forms.person import OrganizationAtlasPersonForm
from ..models.person import GENDER_CATEGORIES, ORGANIZATIONATLAS_FIELDS_PERSON_PRIVATE, OrganizationAtlasPerson
from ..models.party_role import OrganizationAtlasPartyRole
from ..models.reference import OrganizationAtlasReference
from ..models.source import ORGANIZATIONATLAS_FIELDS_AUDIT
from ..models.temporal import ORGANIZATIONATLAS_FIELDS_TEMPORAL_SHORT
from ..services.person_matches import match_person
from ..services.person_sources import refresh_person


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


def birth_date_label(obj):
    if obj is None or not getattr(obj, "pk", None):
        return "-"
    if obj.birth_date:
        return str(obj.birth) if obj.birth_date_precision else obj.birth_date
    recorded = (obj.metadata or {}).get("birth_date")
    return recorded or "-"


def show_person_import(request, result):
    """Say what an import has done."""
    messages.success(
        request,
        _("%(created)s created and %(updated)s updated records.")
        % {"created": result.created, "updated": result.updated},
    )
    if result.to_complete:
        messages.warning(
            request,
            _("%(count)s roles have no clear organization. Find them in “Roles to complete”.")
            % {"count": result.to_complete},
        )
    for error in result.errors:
        messages.error(request, error)


class OrganizationAtlasHeldRoleInline(LargeInlineMixin, GenericTabularInline):
    """Roles that a person holds."""

    model = OrganizationAtlasPartyRole
    ct_field = "party_content_type"
    ct_fk_field = "party_object_id"
    verbose_name = _("Role held")
    verbose_name_plural = _("Roles held")
    show_change_link = True
    extra = 0
    fields = [
        "subject",
        "subject_content_type",
        "subject_object_id",
        "role",
        "title",
        *ORGANIZATIONATLAS_FIELDS_TEMPORAL_SHORT,
        "source_label",
    ]
    readonly_fields = ["subject", "source_label"]
    raw_id_fields = ["role"]
    # A role entered by hand has no office: it is shown with the main ones.
    ordering = [F("office__is_main").desc(nulls_first=True), F("valid_from").desc(nulls_last=True), "pk"]
    count_relation = "roles"

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related("role", "subject_content_type")
            .prefetch_related("subject", "party")
        )


@admin.register(OrganizationAtlasPerson)
class OrganizationAtlasPersonAdmin(with_history(AdminBoostModel)):
    form = OrganizationAtlasPersonForm
    list_display = ["person_display", "roles_display", "birth_date_label", "source_label", "created_at"]
    list_display_links = ["person_display"]
    list_filter = ["source", "country_code", "person_kind", GenderListFilter, "created_at"]
    search_fields = [
        "denomination",
        "first_name",
        "last_name",
        "usual_name",
        "code",
        "data__value",
        "roles__title",
        "source",
    ]
    changeform_actions = {"refresh_person": _("Refresh from sources")}
    readonly_fields = ["uuid", "same_as", *ORGANIZATIONATLAS_FIELDS_AUDIT, "source_label", "birth_date_label"]
    inlines = [
        OrganizationAtlasHeldRoleInline,
        OrganizationAtlasDataInline,
        OrganizationAtlasPersonAddressInline,
        OrganizationAtlasPartyRoleInline,
    ]

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("roles__subject")

    def change_fieldsets(self):
        self.add_to_fieldset(
            _("Person"),
            [
                "source_label",
                "uuid",
                "same_as",
                "code",
                "person_kind",
                "denomination",
                "first_name",
                "last_name",
                "usual_name",
            ],
        )
        self.add_to_fieldset(
            _("To tell namesakes apart"),
            [*ORGANIZATIONATLAS_FIELDS_PERSON_PRIVATE, "birth_date_label"],
        )
        self.add_to_fieldset(
            _("Metadata"),
            ["metadata", *ORGANIZATIONATLAS_FIELDS_AUDIT],
            classes=("collapse",),
        )

    def has_refresh_person_permission(self, request, obj=None):
        return obj is not None and self.has_change_permission(request, obj)

    def handle_refresh_person(self, request, object_id):
        person = get_object_or_404(OrganizationAtlasPerson, pk=object_id)
        if not self.has_refresh_person_permission(request, person):
            raise PermissionDenied
        result = refresh_person(person)
        if result.person is None and not result.errors:
            messages.warning(
                request,
                _("No source knows this person. Add an identifier, such as its Wikidata code, to the data."),
            )
        else:
            show_person_import(request, result)
        return None

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        match_person(form.instance)

    @admin.display(description=_("Person"), ordering="last_name")
    def person_display(self, obj):
        return obj.full_name

    @admin.display(description=_("Organizations"))
    def roles_display(self, obj):
        names = dict.fromkeys(str(role.subject) for role in obj.roles.all())
        return ", ".join(names) or "-"

    @admin.display(description=_("Birth date"))
    def birth_date_label(self, obj):
        return birth_date_label(obj)
