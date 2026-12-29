from django.contrib import admin
from django.contrib.contenttypes.admin import GenericTabularInline
from django.utils.translation import gettext_lazy as _
from django_boosted import AdminBoostModel

from .history import with_history

from ..models.address import OrganizationAtlasAddress
from ..models.source import ORGANIZATIONATLAS_FIELDS_AUDIT, ORGANIZATIONATLAS_FIELDS_SOURCE
from ..models.temporal import ORGANIZATIONATLAS_FIELDS_TEMPORAL


class OrganizationAtlasAddressInline(admin.TabularInline):
    model = OrganizationAtlasAddress
    show_change_link = True
    extra = 1
    fields = ["address", "is_headquarters", "valid_from", "valid_to", "source_label"]
    readonly_fields = ["valid_from", "source_label"]

    def get_queryset(self, request):
        return super().get_queryset(request).organization_owned()


@admin.register(OrganizationAtlasAddress)
class OrganizationAtlasAddressAdmin(with_history(AdminBoostModel)):
    list_display = [
        "organization",
        "owner_display",
        "source_label",
        "address_display",
        "is_headquarters",
        "created_at",
    ]
    list_filter = ["source", "country_code", "is_headquarters", "created_at"]
    search_fields = [
        "organization__denomination",
        "organization__to_organizationatlasdata__value",
    ]
    readonly_fields = [*ORGANIZATIONATLAS_FIELDS_AUDIT, *ORGANIZATIONATLAS_FIELDS_TEMPORAL, "source_label"]
    raw_id_fields = ["organization"]

    def lookup_allowed(self, lookup, value, request=None):
        if lookup in {"content_type__model", "object_id"}:
            return True
        return super().lookup_allowed(lookup, value, request)

    def change_fieldsets(self):
        self.add_to_fieldset(
            None,
            (
                "organization",
                "content_type",
                "object_id",
                "address",
                "is_headquarters",
                *ORGANIZATIONATLAS_FIELDS_TEMPORAL,
            ),
        )
        self.add_to_fieldset(_("source"), ORGANIZATIONATLAS_FIELDS_SOURCE)

    @admin.display(description=_("Owner"))
    def owner_display(self, obj: OrganizationAtlasAddress) -> str:
        return str(obj.owner or obj.organization)

    def address_display(self, obj: OrganizationAtlasAddress) -> str:
        return str(obj.address) if obj.address else "-"

    address_display.short_description = _("Address")


class OrganizationAtlasPersonAddressInline(GenericTabularInline):
    model = OrganizationAtlasAddress
    ct_field = "content_type"
    ct_fk_field = "object_id"
    show_change_link = True
    extra = 1
    fields = ["organization", "address", "valid_from", "valid_to", "source_label"]
    readonly_fields = ["source_label"]
    raw_id_fields = ["organization"]

    def get_queryset(self, request):
        return super().get_queryset(request).person_owned()
