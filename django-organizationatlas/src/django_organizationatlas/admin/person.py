from django.contrib import admin, messages
from django.contrib.contenttypes.admin import GenericTabularInline
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _
from django_boosted import AdminBoostModel

from .history import with_history

from .address import OrganizationAtlasPersonAddressInline
from .data import OrganizationAtlasDataInline
from .party import OrganizationAtlasPartyRoleInline
from ..forms.person import OrganizationAtlasPersonForm
from ..models.person import GENDER_CATEGORIES, ORGANIZATIONATLAS_FIELDS_PERSON_PRIVATE, OrganizationAtlasPerson
from ..models.party_role import OrganizationAtlasPartyRole
from ..models.person_match import OrganizationAtlasPersonMatch
from ..models.reference import OrganizationAtlasReference
from ..models.source import ORGANIZATIONATLAS_FIELDS_AUDIT, ORGANIZATIONATLAS_FIELDS_SOURCE
from ..models.temporal import ORGANIZATIONATLAS_FIELDS_TEMPORAL
from ..services.person_matches import birth_place, match_person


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


class OrganizationAtlasHeldRoleInline(GenericTabularInline):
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
        *ORGANIZATIONATLAS_FIELDS_TEMPORAL,
        "source_label",
    ]
    readonly_fields = ["subject", "source_label"]
    raw_id_fields = ["role"]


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
        return _birth_date_label(obj)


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
    roles = [f"{role.title or role.role.display_code} ({role.subject})" for role in person.roles.all()]
    birth = [str(_birth_date_label(person)), birth_place(person)]
    details = [*(item for item in birth if item and item != "-"), *roles, person.source_label()]
    return " · ".join(details)
