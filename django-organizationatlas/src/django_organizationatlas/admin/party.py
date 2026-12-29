from django.contrib import admin
from django.contrib.contenttypes.models import ContentType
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


class KnownSubjectFilter(admin.SimpleListFilter):
    title = _("Organization")
    parameter_name = "subject"

    def lookups(self, request, model_admin):
        return (("to_complete", _("To complete")), ("known", _("Known")))

    def queryset(self, request, queryset):
        if self.value() in ("to_complete", "known"):
            return queryset.filter(subject_object_id__isnull=self.value() == "to_complete")
        return queryset


# Django refuses a form of more than 1000 fields, and a role has twelve.
MAX_EDITABLE_ROWS = 50


class LargeInlineMixin:
    """Show a long list without fields. Each row still opens its own page."""

    def _is_editable(self, obj):
        if obj is None or not obj.pk:
            return True
        owner = {self.ct_field: ContentType.objects.get_for_model(obj), self.ct_fk_field: obj.pk}
        return self.model._base_manager.filter(**owner).count() <= MAX_EDITABLE_ROWS

    def has_add_permission(self, request, obj=None):
        return super().has_add_permission(request, obj) and self._is_editable(obj)

    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj) and self._is_editable(obj)

    def has_delete_permission(self, request, obj=None):
        return super().has_delete_permission(request, obj) and self._is_editable(obj)


class OrganizationAtlasPartyRoleInline(LargeInlineMixin, GenericTabularInline):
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
    list_filter = [KnownSubjectFilter, "source", "role", "is_main", "valid_from", "created_at"]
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
    readonly_fields = [*ORGANIZATIONATLAS_FIELDS_AUDIT, "source_label", "subject_clues"]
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

    @admin.display(description=_("What the source says of the place"))
    def subject_clues(self, obj):
        details = obj.metadata or {}
        names = [str(choice.get("name") or "") for choice in details.get("organization_choices") or []]
        return ", ".join(filter(None, [*names, str(details.get("jurisdiction") or "")])) or "-"

    def change_fieldsets(self):
        self.add_to_fieldset(
            None,
            [
                "subject_content_type",
                "subject_object_id",
                "subject_clues",
                "party_content_type",
                "party_object_id",
                "role",
                "title",
                "is_main",
                "percentage",
                *ORGANIZATIONATLAS_FIELDS_TEMPORAL,
            ],
        )
        self.add_to_fieldset(_("Source"), ORGANIZATIONATLAS_FIELDS_SOURCE)
