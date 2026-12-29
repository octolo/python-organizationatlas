from django import forms
from django.contrib import admin, messages
from django.db.models import Count
from django.shortcuts import redirect
from django.utils.translation import gettext_lazy as _
from django_boosted import AdminBoostModel

from .history import with_history

from ..models.office import OrganizationAtlasOffice, OrganizationAtlasRoleDraft
from ..models.organization import OrganizationAtlasOrganization
from ..models.source import ORGANIZATIONATLAS_FIELDS_AUDIT, ORGANIZATIONATLAS_FIELDS_SOURCE
from ..services.person_sources import apply_office, complete_role


class ChosenRoleFilter(admin.SimpleListFilter):
    title = _("Role")
    parameter_name = "chosen"

    def lookups(self, request, model_admin):
        return (("no", _("To choose")), ("yes", _("Chosen")))

    def queryset(self, request, queryset):
        if self.value() in ("yes", "no"):
            return queryset.filter(role__isnull=self.value() == "no")
        return queryset


@admin.register(OrganizationAtlasOffice)
class OrganizationAtlasOfficeAdmin(with_history(AdminBoostModel)):
    list_display = [
        "title_display",
        "code",
        "role",
        "organization",
        "is_main",
        "body_type",
        "source",
        "roles_count",
        "drafts_count",
    ]
    list_display_links = ["title_display"]
    list_filter = [ChosenRoleFilter, "is_main", "source", "body_type"]
    search_fields = ["title", "code"]
    readonly_fields = [*ORGANIZATIONATLAS_FIELDS_AUDIT, "source_label"]
    raw_id_fields = ["role", "organization"]

    def has_add_permission(self, request):
        # An import creates the offices of its source.
        return False

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related("role__category", "organization")
            .annotate(
                sql_roles=Count("party_roles", distinct=True),
                sql_drafts=Count("role_drafts", distinct=True),
            )
        )

    def change_fieldsets(self):
        self.add_to_fieldset(None, ["title", "code", "role", "organization", "is_main", "body_type"])
        self.add_to_fieldset(_("Source"), ORGANIZATIONATLAS_FIELDS_SOURCE)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if not {"role", "organization"}.isdisjoint(form.changed_data):
            changed, completed = apply_office(obj)
            messages.info(
                request,
                _("%(changed)s roles changed, %(completed)s completed.") % {"changed": changed, "completed": completed},
            )

    @admin.display(description=_("Title"), ordering="title")
    def title_display(self, obj):
        return str(obj)

    @admin.display(description=_("Roles"), ordering="sql_roles")
    def roles_count(self, obj):
        return obj.sql_roles

    @admin.display(description=_("To complete"), ordering="sql_drafts")
    def drafts_count(self, obj):
        return obj.sql_drafts


class OrganizationAtlasRoleDraftForm(forms.ModelForm):
    organization = forms.ModelChoiceField(
        queryset=OrganizationAtlasOrganization.objects.all(),
        label=_("Organization"),
        required=False,
        help_text=_("Where this role is held. Saving creates the role."),
        widget=forms.NumberInput(attrs={"class": "vForeignKeyRawIdAdminField"}),
    )

    class Meta:
        model = OrganizationAtlasRoleDraft
        fields: list[str] = []


@admin.register(OrganizationAtlasRoleDraft)
class OrganizationAtlasRoleDraftAdmin(with_history(AdminBoostModel)):
    form = OrganizationAtlasRoleDraftForm
    list_display = ["person", "title", "period", "choices", "source"]
    list_filter = ["source", "office__body_type"]
    search_fields = ["person__last_name", "person__first_name", "person__usual_name", "office__title"]
    readonly_fields = ["person", "title", "office", "period", "choices", "source_label"]

    def has_add_permission(self, request):
        return False

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("person", "office")

    def change_fieldsets(self):
        self.add_to_fieldset(None, ["person", "title", "period", "choices", "organization", "office", "source_label"])

    def save_model(self, request, obj, form, change):
        organization = form.cleaned_data.get("organization")
        if organization is None:
            return
        role = complete_role(obj, organization)
        if role is None:
            messages.error(request, _("This person already holds this role there, without an end."))
        else:
            request._organizationatlas_role = role

    def response_change(self, request, obj):
        role = getattr(request, "_organizationatlas_role", None)
        if role is None:
            return super().response_change(request, obj)
        messages.success(request, _("The role was created."))
        return redirect("admin:django_organizationatlas_organizationatlaspartyrole_change", role.pk)

    def log_change(self, request, obj, message):
        # Once completed, there is nothing left to point to.
        return super().log_change(request, obj, message) if obj.pk else None

    @admin.display(description=_("Title"))
    def title(self, obj):
        return obj.title

    @admin.display(description=_("Period"))
    def period(self, obj):
        return f"{obj.item.get('valid_from') or '?'} – {obj.item.get('valid_to') or ''}".strip()

    @admin.display(description=_("Possible organizations"))
    def choices(self, obj):
        names = [str(choice.get("name") or "") for choice in obj.item.get("organization_choices") or []]
        place = (obj.item.get("metadata") or {}).get("jurisdiction")
        return ", ".join(filter(None, names)) or place or "-"
