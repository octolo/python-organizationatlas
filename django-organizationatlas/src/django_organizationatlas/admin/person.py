from django.contrib import admin
from django.utils.translation import gettext_lazy as _
from django_boosted import AdminBoostModel

from .history import with_history

from .party import OrganizationAtlasPartyRoleInline
from ..forms.person import OrganizationAtlasPersonForm
from ..models.person import OrganizationAtlasPerson
from ..models.source import ORGANIZATIONATLAS_FIELDS_AUDIT, ORGANIZATIONATLAS_FIELDS_SOURCE
from ..models.temporal import ORGANIZATIONATLAS_FIELDS_TEMPORAL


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
        "organization",
        "person_kind",
        "officer_or_owner",
        "role",
        *ORGANIZATIONATLAS_FIELDS_TEMPORAL,
        "gender",
        "full_name",
        "birth_date_label",
        "created_at",
    ]
    list_filter = ["person_kind", "officer_or_owner", "gender", "created_at"]
    search_fields = ["organization__denomination", "denomination", "role", "first_name", "last_name"]
    readonly_fields = [*ORGANIZATIONATLAS_FIELDS_AUDIT, "source_label", "birth_date_label"]
    raw_id_fields = ["organization"]
    inlines = [OrganizationAtlasPartyRoleInline]

    def change_fieldsets(self):
        self.add_to_fieldset(
            None,
            [
                "organization",
                "person_kind",
                "officer_or_owner",
                "role",
                *ORGANIZATIONATLAS_FIELDS_TEMPORAL,
            ],
        )
        self.add_to_fieldset(
            _("Identity"),
            [
                "denomination",
                "first_name",
                "last_name",
                "gender",
                "birth_date",
                "birth_date_label",
            ],
        )
        self.add_to_fieldset(_("Source"), ORGANIZATIONATLAS_FIELDS_SOURCE)

    @admin.display(description=_("Birth date"))
    def birth_date_label(self, obj):
        return _birth_date_label(obj)
