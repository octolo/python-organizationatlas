from django.contrib import admin
from django.utils.translation import gettext_lazy as _
from django_boosted import AdminBoostModel

from .history import with_history

from ..models.source import ORGANIZATIONATLAS_FIELDS_AUDIT, ORGANIZATIONATLAS_FIELDS_SOURCE
from ..models.stakeholder import OrganizationAtlasStakeholderRelation
from ..models.temporal import ORGANIZATIONATLAS_FIELDS_TEMPORAL


class OrganizationAtlasStakeholderRelationInline(admin.TabularInline):
    model = OrganizationAtlasStakeholderRelation
    fk_name = "to_organization"
    show_change_link = True
    extra = 0
    fields = [
        "content_type",
        "object_id",
        "relation_type",
        "percentage",
        "shares_count",
        "other",
        "valid_from",
        "valid_to",
    ]
    readonly_fields = ["valid_from"]
    raw_id_fields = ["relation_type"]


@admin.register(OrganizationAtlasStakeholderRelation)
class OrganizationAtlasStakeholderRelationAdmin(with_history(AdminBoostModel)):
    list_display = [
        "to_organization",
        "relation_type",
        "percentage",
        "shares_count",
        "source_label",
        "created_at",
    ]
    list_filter = ["relation_type", "created_at"]
    search_fields = [
        "to_organization__denomination",
        "to_organization__code",
        "other",
    ]
    readonly_fields = [*ORGANIZATIONATLAS_FIELDS_AUDIT, *ORGANIZATIONATLAS_FIELDS_TEMPORAL, "source_label"]
    raw_id_fields = ["to_organization", "relation_type"]

    def change_fieldsets(self):
        self.add_to_fieldset(
            None,
            [
                "content_type",
                "object_id",
                "to_organization",
                "relation_type",
                "percentage",
                "shares_count",
                "other",
                *ORGANIZATIONATLAS_FIELDS_TEMPORAL,
            ],
        )
        self.add_to_fieldset(_("Source"), ORGANIZATIONATLAS_FIELDS_SOURCE)
