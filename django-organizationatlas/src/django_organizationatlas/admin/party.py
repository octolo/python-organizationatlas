from django.contrib import admin
from django.contrib.contenttypes.admin import GenericTabularInline
from django.contrib.contenttypes.forms import BaseGenericInlineFormSet
from django.utils.html import escape
from django.utils.translation import gettext_lazy as _
from django_boosted import AdminBoostModel
from django_boosted.admin.format import format_with_help_text

from .history import with_history

from ..models.grouping import OrganizationAtlasGrouping
from ..models.party_role import OrganizationAtlasPartyRole
from ..models.source import ORGANIZATIONATLAS_FIELDS_AUDIT, ORGANIZATIONATLAS_FIELDS_SOURCE
from ..models.temporal import ORGANIZATIONATLAS_FIELDS_TEMPORAL, ORGANIZATIONATLAS_FIELDS_TEMPORAL_SHORT
from ..services.person_matches import match_role_holders


class OrganizationAtlasPartyRoleFormSet(BaseGenericInlineFormSet):
    def save(self, commit=True):
        roles = super().save(commit)
        if commit:
            match_role_holders(roles)
        return roles


# Django refuses a form of more than 1000 fields, and a role has twelve.
MAX_EDITABLE_ROWS = 50


class LargeInlineMixin:
    """Show a long list without fields. Each row still opens its own page."""

    count_relation = ""

    def _is_editable(self, obj):
        return obj is None or not obj.pk or getattr(obj, self.count_relation).count() <= MAX_EDITABLE_ROWS

    def has_add_permission(self, request, obj=None):
        return super().has_add_permission(request, obj) and self._is_editable(obj)

    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj) and self._is_editable(obj)

    def has_delete_permission(self, request, obj=None):
        return super().has_delete_permission(request, obj) and self._is_editable(obj)


class OrganizationAtlasPartyRoleInline(LargeInlineMixin, GenericTabularInline):
    count_relation = "party_roles"
    model = OrganizationAtlasPartyRole
    ct_field = "subject_content_type"
    ct_fk_field = "subject_object_id"
    extra = 0
    show_change_link = True
    fields = [
        "party",
        "party_content_type",
        "party_object_id",
        "role",
        "title",
        "percentage",
        *ORGANIZATIONATLAS_FIELDS_TEMPORAL_SHORT,
        "source_label",
    ]
    readonly_fields = ["party", "source_label"]
    raw_id_fields = ["role"]
    formset = OrganizationAtlasPartyRoleFormSet  # type: ignore[assignment]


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
    list_display = [
        "party_display",
        "subject",
        "role",
        "percentage",
        "valid_from",
        "valid_to",
        "source_label",
        "created_at",
    ]
    list_filter = ["source", "role", "office__is_main", "office__body_type", "valid_from", "created_at"]
    search_fields = [
        "title",
        "source",
        "person__last_name",
        "person__first_name",
        "person__usual_name",
        "person__denomination",
        "party_organization__denomination",
        "organization__denomination",
    ]
    readonly_fields = [*ORGANIZATIONATLAS_FIELDS_AUDIT, "source_label", "office"]
    raw_id_fields = ["role"]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("role").prefetch_related("party", "subject")

    def lookup_allowed(self, lookup, value, request=None):
        return lookup == "subject_content_type__model" or super().lookup_allowed(lookup, value, request)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        match_role_holders([obj])

    @admin.display(description=_("Party"))
    def party_display(self, obj):
        return format_with_help_text(escape(str(obj.party)), obj.title)

    def change_fieldsets(self):
        self.add_to_fieldset(
            None,
            [
                "subject_content_type",
                "subject_object_id",
                "party_content_type",
                "party_object_id",
                "role",
                "title",
                "office",
                "percentage",
                *ORGANIZATIONATLAS_FIELDS_TEMPORAL,
            ],
        )
        self.add_to_fieldset(_("Source"), ORGANIZATIONATLAS_FIELDS_SOURCE)
