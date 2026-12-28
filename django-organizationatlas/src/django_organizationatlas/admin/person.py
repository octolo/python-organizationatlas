from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.utils.html import escape
from django.utils.translation import gettext_lazy as _
from django_boosted import AdminBoostModel
from django_boosted.admin.format import format_with_help_text

from .history import with_history

from .address import OrganizationAtlasPersonAddressInline
from .party import OrganizationAtlasPartyRoleInline
from ..forms.person import OrganizationAtlasPersonForm
from ..models.person import GENDER_CATEGORIES, ORGANIZATIONATLAS_FIELDS_PERSON_PRIVATE, OrganizationAtlasPerson
from ..models.person_match import OrganizationAtlasPersonCode, OrganizationAtlasPersonMatch
from ..models.person_role import OrganizationAtlasPersonRole
from ..models.reference import OrganizationAtlasReference
from ..models.source import ORGANIZATIONATLAS_FIELDS_AUDIT, ORGANIZATIONATLAS_FIELDS_SOURCE
from ..models.temporal import ORGANIZATIONATLAS_FIELDS_TEMPORAL
from ..services.person_matches import match_person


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
        return str(obj.birth) if obj.birth_date_precision else obj.birth_date
    recorded = (obj.metadata or {}).get("birth_date")
    return recorded or "-"


class OrganizationAtlasOrganizationPersonInline(admin.TabularInline):
    """People of an organization."""

    model = OrganizationAtlasPersonRole
    show_change_link = True
    extra = 0
    fields = [
        "person",
        "officer_or_owner",
        "role",
        *ORGANIZATIONATLAS_FIELDS_TEMPORAL,
        "full_name",
        "birth_date_label",
        "created_at",
    ]
    readonly_fields = ["full_name", "birth_date_label", "created_at"]
    raw_id_fields = ["person"]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("person")

    @admin.display(description=_("Name"))
    def full_name(self, obj):
        return obj.person.full_name if obj.person_id else "-"

    @admin.display(description=_("Birth date"))
    def birth_date_label(self, obj):
        return _birth_date_label(obj.person if obj.person_id else None)


class OrganizationAtlasPersonRoleInline(admin.TabularInline):
    """Organizations of a person."""

    model = OrganizationAtlasPersonRole
    show_change_link = True
    extra = 0
    fields = ["organization", "officer_or_owner", "role", *ORGANIZATIONATLAS_FIELDS_TEMPORAL, "source_label"]
    readonly_fields = ["source_label"]
    raw_id_fields = ["organization"]


class OrganizationAtlasPersonCodeInline(admin.TabularInline):
    model = OrganizationAtlasPersonCode
    show_change_link = True
    extra = 0
    fields = ["scheme", "code", "source_label"]
    readonly_fields = ["source_label"]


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
        "codes__code",
        "roles__role",
        "roles__organization__denomination",
        "source",
    ]
    readonly_fields = ["uuid", "same_as", *ORGANIZATIONATLAS_FIELDS_AUDIT, "source_label", "birth_date_label"]
    inlines = [
        OrganizationAtlasPersonRoleInline,
        OrganizationAtlasPersonCodeInline,
        OrganizationAtlasPersonAddressInline,
        OrganizationAtlasPartyRoleInline,
    ]

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("roles__organization")

    def change_fieldsets(self):
        self.add_to_fieldset(
            _("Person"),
            [
                "source_label",
                "uuid",
                "same_as",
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

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        match_person(form.instance)

    @admin.display(description=_("Person"), ordering="last_name")
    def person_display(self, obj):
        return obj.full_name

    @admin.display(description=_("Organizations"))
    def roles_display(self, obj):
        names = dict.fromkeys(role.organization.denomination for role in obj.roles.all())
        return ", ".join(names) or "-"

    @admin.display(description=_("Birth date"))
    def birth_date_label(self, obj):
        return _birth_date_label(obj)


@admin.register(OrganizationAtlasPersonRole)
class OrganizationAtlasPersonRoleAdmin(with_history(AdminBoostModel)):
    list_display = [
        "person_display",
        "organization_display",
        "officer_or_owner",
        "birth_date_label",
        "valid_from",
        "valid_to",
        "created_at",
    ]
    list_display_links = ["person_display"]
    list_filter = ["source", "country_code", "officer_or_owner", "valid_from", "created_at"]
    search_fields = [
        "organization__denomination",
        "person__denomination",
        "person__first_name",
        "person__last_name",
        "person__usual_name",
        "role",
        "source",
    ]
    readonly_fields = [*ORGANIZATIONATLAS_FIELDS_AUDIT, "source_label"]
    raw_id_fields = ["person", "organization"]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("organization", "person")

    def change_fieldsets(self):
        self.add_to_fieldset(
            None,
            ["person", "organization", "officer_or_owner", "role", *ORGANIZATIONATLAS_FIELDS_TEMPORAL],
        )
        self.add_to_fieldset(_("Source"), ORGANIZATIONATLAS_FIELDS_SOURCE)

    @admin.display(description=_("Person"), ordering="person__last_name")
    def person_display(self, obj):
        return format_with_help_text(escape(obj.person.full_name), obj.role)

    @admin.display(description=_("Organization"), ordering="organization__denomination")
    def organization_display(self, obj):
        return format_with_help_text(escape(obj.organization.denomination), obj.source_label())

    @admin.display(description=_("Birth date"))
    def birth_date_label(self, obj):
        return _birth_date_label(obj.person)


@admin.register(OrganizationAtlasPersonMatch)
class OrganizationAtlasPersonMatchAdmin(with_history(AdminBoostModel)):
    list_display = ["__str__", "status", "reasons", "first_details", "second_details", "created_at"]
    list_filter = ["status", "created_at"]
    search_fields = ["first__last_name", "first__denomination", "second__last_name", "second__denomination"]
    readonly_fields = [
        "status",
        "reasons",
        "first_details",
        "second_details",
        *ORGANIZATIONATLAS_FIELDS_AUDIT,
        "source_label",
    ]
    raw_id_fields = ["first", "second"]
    actions = ["confirm_matches", "reject_matches"]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("first", "second")

    def get_readonly_fields(self, request, obj=None):
        fields = [*super().get_readonly_fields(request, obj)]
        return [*fields, "first", "second"] if obj else fields

    def change_fieldsets(self):
        self.add_to_fieldset(None, ["first", "first_details", "second", "second_details", "status", "reasons"])
        self.add_to_fieldset(_("Source"), ORGANIZATIONATLAS_FIELDS_SOURCE)

    def delete_queryset(self, request, queryset):
        for match in queryset:
            match.delete()

    @admin.action(description=_("Same person: link the records"), permissions=["change"])
    def confirm_matches(self, request, queryset):
        confirmed = 0
        for match in queryset:
            try:
                match.confirm()
            except ValidationError as error:
                self.message_user(request, f"{match}: {' '.join(error.messages)}", level=messages.ERROR)
            else:
                confirmed += 1
        self.message_user(request, _("%(count)s matches confirmed.") % {"count": confirmed})

    @admin.action(description=_("Different persons: do not suggest again"), permissions=["change"])
    def reject_matches(self, request, queryset):
        for match in queryset:
            match.reject()
        self.message_user(request, _("Answer saved."))

    @admin.display(description=_("First record"))
    def first_details(self, obj):
        return _match_details(obj.first if obj and obj.first_id else None)

    @admin.display(description=_("Second record"))
    def second_details(self, obj):
        return _match_details(obj.second if obj and obj.second_id else None)


def _match_details(person):
    if person is None:
        return "-"
    roles = [f"{role.role or role.officer_or_owner} ({role.organization.denomination})" for role in person.roles.all()]
    birth = [str(_birth_date_label(person)), person.birth_place]
    details = [*(item for item in birth if item and item != "-"), *roles, person.source_label()]
    return " · ".join(details)
