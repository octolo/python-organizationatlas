from django.contrib import admin, messages
from django.contrib.admin.utils import unquote
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from django_boosted import AdminBoostModel

from ...models.person import OrganizationAtlasPerson
from ...models.virtuals.person import OrganizationAtlasVirtualPerson
from ...services.person_sources import find_person, given_date, import_person, search_persons
from ..person import show_person_import
from ._base import ReadOnlyVirtualAdmin


@admin.register(OrganizationAtlasVirtualPerson)
class OrganizationAtlasVirtualPersonAdmin(ReadOnlyVirtualAdmin, AdminBoostModel):
    """Search the sources by name, then store the person that was chosen."""

    list_display = ["usual_name", "description", "birth_date_label", "birth_place", "reference", "backend_name"]
    search_fields = ["usual_name"]
    search_help_text = _("Search a name in every source of persons.")
    changeform_actions = {
        "import_person": _("Import this person"),
        "show_person": _("Show Person"),
    }
    fieldsets = [
        (
            None,
            {
                "fields": (
                    "usual_name",
                    "description",
                    "birth_date_label",
                    "birth_place",
                    "death_date",
                    "page",
                    "backend_name",
                    "reference",
                )
            },
        ),
    ]
    readonly_fields = ["birth_date_label", "page"]

    def get_queryset(self, request):
        query = request.GET.get("q", "").strip()
        if not query:
            return self.model.objects.none()
        errors: list[str] = []
        rows = search_persons(query, errors=errors)
        for error in errors:
            messages.warning(request, error)
        return self.model.objects.from_rows(rows)

    def get_search_results(self, request, queryset, search_term):
        return queryset, False

    def get_object(self, request, object_id, from_field=None):
        source, _separator, code = unquote(object_id).partition(":")
        try:
            row = find_person(source, code)
        except Exception as exc:
            messages.error(request, f"{source}: {exc}")
            row = None
        return self.model.objects.from_rows([row] if row else []).first()

    def _stored(self, obj):
        return OrganizationAtlasPerson.objects.filter(source=obj.backend, code=obj.reference).order_by("pk").first()

    def has_import_person_permission(self, request, obj=None):
        return obj is not None and request.user.has_perm("django_organizationatlas.add_organizationatlasperson")

    def handle_import_person(self, request, object_id):
        if not request.user.has_perm("django_organizationatlas.add_organizationatlasperson"):
            raise PermissionDenied
        source, _separator, code = unquote(object_id).partition(":")
        try:
            result = import_person(source, code)
        except Exception as exc:
            messages.error(request, f"{source}: {exc}")
            return redirect("admin:django_organizationatlas_organizationatlasvirtualperson_changelist")
        show_person_import(request, result)
        return redirect("admin:django_organizationatlas_organizationatlasperson_change", result.person.pk)

    def has_show_person_permission(self, request, obj=None):
        return obj is not None and self._stored(obj) is not None

    def handle_show_person(self, request, object_id):
        source, _separator, code = unquote(object_id).partition(":")
        person = OrganizationAtlasPerson.objects.filter(source=source, code=code).order_by("pk").first()
        if person is None:
            return None
        return redirect("admin:django_organizationatlas_organizationatlasperson_change", person.pk)

    @admin.display(description=_("Birth date"))
    def birth_date_label(self, obj):
        birth = given_date(obj.birth_date, obj.birth_date_precision)
        return str(birth) if birth.earliest else obj.birth_date or "-"

    @admin.display(description=_("Page"))
    def page(self, obj):
        if not obj.url.startswith("https://"):
            return "-"
        return format_html('<a href="{0}" target="_blank" rel="noopener">{0}</a>', obj.url)
