from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _
from django_boosted import AdminBoostModel

from ..models.organization_match import OrganizationAtlasOrganizationMatch
from ..models.person_match import OrganizationAtlasPersonMatch
from ..models.source import ORGANIZATIONATLAS_FIELDS_AUDIT, ORGANIZATIONATLAS_FIELDS_SOURCE
from ..services.organization_matches import organization_codes
from ..services.person_matches import birth_place
from .history import with_history
from .person import birth_date_label


class OrganizationAtlasMatchAdmin(with_history(AdminBoostModel)):
    """Review of the records that may describe the same thing."""

    list_display = ["__str__", "status", "reasons", "first_details", "second_details", "created_at"]
    list_filter = ["status", "created_at"]
    search_fields = ["first__denomination", "second__denomination"]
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

    @admin.action(description=_("Same: link the records"), permissions=["change"])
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

    @admin.action(description=_("Different: do not suggest again"), permissions=["change"])
    def reject_matches(self, request, queryset):
        for match in queryset:
            match.reject()
        self.message_user(request, _("Answer saved."))

    @admin.display(description=_("First record"))
    def first_details(self, obj):
        return self.record_details(obj.first if obj and obj.first_id else None)

    @admin.display(description=_("Second record"))
    def second_details(self, obj):
        return self.record_details(obj.second if obj and obj.second_id else None)

    def record_details(self, record):
        return "-" if record is None else " · ".join([record.source_label(), *self.details(record)])

    def details(self, record) -> list[str]:
        """What helps to compare two records."""
        return []


@admin.register(OrganizationAtlasPersonMatch)
class OrganizationAtlasPersonMatchAdmin(OrganizationAtlasMatchAdmin):
    search_fields = ["first__last_name", "first__denomination", "second__last_name", "second__denomination"]

    def details(self, person):
        birth = [str(birth_date_label(person)), birth_place(person)]
        roles = [f"{role.title or role.role.display_code} ({role.subject or '?'})" for role in person.roles.all()]
        return [*(item for item in birth if item and item != "-"), *roles]


@admin.register(OrganizationAtlasOrganizationMatch)
class OrganizationAtlasOrganizationMatchAdmin(OrganizationAtlasMatchAdmin):
    def details(self, organization):
        return [f"{scheme} {code}" for scheme, code in sorted(organization_codes(organization))]
