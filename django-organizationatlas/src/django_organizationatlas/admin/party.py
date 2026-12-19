from django.contrib import admin
from django.contrib.contenttypes.admin import GenericTabularInline
from django.utils.translation import gettext_lazy as _
from django_boosted import AdminBoostModel

from .history import with_history

from ..models.grouping import OrganizationAtlasGrouping
from ..models.party_role import OrganizationAtlasPartyRole
from ..models.source import ORGANIZATIONATLAS_FIELDS_AUDIT, ORGANIZATIONATLAS_FIELDS_SOURCE
from ..models.temporal import ORGANIZATIONATLAS_FIELDS_TEMPORAL


class OrganizationAtlasPartyRoleInline(GenericTabularInline):
    model = OrganizationAtlasPartyRole
    ct_field = "subject_content_type"
    ct_fk_field = "subject_object_id"
    extra = 0
    show_change_link = True
    fields = [
        "party_content_type",
        "party_object_id",
        "role",
        "percentage",
        "valid_from",
        "valid_to",
    ]
    raw_id_fields = ["role"]


@admin.register(OrganizationAtlasGrouping)
class OrganizationAtlasGroupingAdmin(with_history(AdminBoostModel)):
    list_display = ["name", "kind", "source_label", "created_at"]
    list_filter = ["kind", "created_at"]
    search_fields = ["name"]
    readonly_fields = [*ORGANIZATIONATLAS_FIELDS_AUDIT, "source_label"]
    raw_id_fields = ["kind"]
    inlines = [OrganizationAtlasPartyRoleInline]

    def change_fieldsets(self):
        self.add_to_fieldset(None, ["name", "kind"])
        self.add_to_fieldset(_("Source"), ORGANIZATIONATLAS_FIELDS_SOURCE)


@admin.register(OrganizationAtlasPartyRole)
class OrganizationAtlasPartyRoleAdmin(with_history(AdminBoostModel)):
    list_display = ["role", "percentage", "valid_from", "valid_to", "source_label", "created_at"]
    list_filter = ["role", "created_at"]
    readonly_fields = [*ORGANIZATIONATLAS_FIELDS_AUDIT, "source_label"]
    raw_id_fields = ["role"]

    def change_fieldsets(self):
        self.add_to_fieldset(
            None,
            [
                "subject_content_type",
                "subject_object_id",
                "party_content_type",
                "party_object_id",
                "role",
                "percentage",
                *ORGANIZATIONATLAS_FIELDS_TEMPORAL,
            ],
        )
        self.add_to_fieldset(_("Source"), ORGANIZATIONATLAS_FIELDS_SOURCE)
