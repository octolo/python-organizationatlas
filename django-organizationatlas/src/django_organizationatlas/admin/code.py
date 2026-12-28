from django.contrib import admin

from ..models.code import OrganizationAtlasCode
from ..models.temporal import ORGANIZATIONATLAS_FIELDS_TEMPORAL


class OrganizationAtlasCodeInline(admin.TabularInline):
    """Other codes of the organization: its main code is edited on the organization."""

    model = OrganizationAtlasCode
    show_change_link = True
    extra = 0
    fields = ["scheme", "code", *ORGANIZATIONATLAS_FIELDS_TEMPORAL, "source_label"]
    readonly_fields = ["source_label"]

    def get_queryset(self, request):
        return super().get_queryset(request).filter(is_main=False)
