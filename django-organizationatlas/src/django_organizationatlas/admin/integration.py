from django import forms
from django.contrib import admin
from django.utils.translation import gettext_lazy as _
from django_boosted import AdminBoostModel, NestedStackedInline

from .history import with_history

from ..models.integration import (
    OrganizationAtlasOrganizationIntegration,
    OrganizationAtlasOrganizationIntegrationValue,
)
from ..models.reference import OrganizationAtlasReference
from ..models.source import ORGANIZATIONATLAS_FIELDS_AUDIT


class OrganizationAtlasOrganizationIntegrationValueForm(forms.ModelForm):
    class Meta:
        model = OrganizationAtlasOrganizationIntegrationValue
        fields = ["field", "value"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.is_secret:
            self.fields["value"].widget = forms.PasswordInput(render_value=True)


class OrganizationAtlasOrganizationIntegrationValueInline(admin.TabularInline):
    model = OrganizationAtlasOrganizationIntegrationValue
    form = OrganizationAtlasOrganizationIntegrationValueForm
    extra = 1
    fields = ["field", "value"]

    def get_formset(self, request, obj=None, **kwargs):
        self._parent_integration = obj
        return super().get_formset(request, obj, **kwargs)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "field":
            queryset = OrganizationAtlasReference.objects.integration_fields()
            parent = getattr(self, "_parent_integration", None)
            if parent is not None and parent.pk and parent.integration_id:
                queryset = queryset.filter(
                    pk__in=parent.integration.requirement_links.values_list("field_id", flat=True),
                )
            kwargs["queryset"] = queryset
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


class OrganizationAtlasOrganizationIntegrationInline(NestedStackedInline):
    model = OrganizationAtlasOrganizationIntegration
    show_change_link = True
    extra = 1
    fields = ["integration", "enabled"]
    inlines = [OrganizationAtlasOrganizationIntegrationValueInline]

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "integration":
            kwargs["queryset"] = OrganizationAtlasReference.objects.integrations()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


@admin.register(OrganizationAtlasOrganizationIntegration)
class OrganizationAtlasOrganizationIntegrationAdmin(with_history(AdminBoostModel)):
    list_display = ["organization", "integration", "enabled"]
    list_filter = ["enabled", "integration"]
    search_fields = [
        "organization__denomination",
        "organization__code",
        "integration__code",
        "integration__description",
    ]
    raw_id_fields = ["organization"]
    inlines = [OrganizationAtlasOrganizationIntegrationValueInline]
    readonly_fields = [*ORGANIZATIONATLAS_FIELDS_AUDIT]

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "integration":
            kwargs["queryset"] = OrganizationAtlasReference.objects.integrations()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def change_fieldsets(self):
        self.add_to_fieldset(None, ["organization", "integration", "enabled"])
        self.add_to_fieldset(_("Audit"), ORGANIZATIONATLAS_FIELDS_AUDIT)


@admin.register(OrganizationAtlasOrganizationIntegrationValue)
class OrganizationAtlasOrganizationIntegrationValueAdmin(with_history(AdminBoostModel)):
    form = OrganizationAtlasOrganizationIntegrationValueForm
    list_display = ["organization_integration", "field", "masked_value"]
    list_filter = ["field"]
    search_fields = [
        "organization_integration__organization__denomination",
        "field__code",
    ]
    raw_id_fields = ["organization_integration"]
    readonly_fields = [*ORGANIZATIONATLAS_FIELDS_AUDIT]

    def lookup_allowed(self, lookup, value, request=None):
        if lookup == "organization_integration__organization_id":
            return True
        return super().lookup_allowed(lookup, value, request)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "field":
            kwargs["queryset"] = OrganizationAtlasReference.objects.integration_fields()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    @admin.display(description=_("Value"))
    def masked_value(self, obj):
        if obj is None:
            return ""
        if obj.is_secret:
            return "••••"
        return obj.value

    def change_fieldsets(self):
        self.add_to_fieldset(None, ["organization_integration", "field", "value"])
        self.add_to_fieldset(_("Audit"), ORGANIZATIONATLAS_FIELDS_AUDIT)
