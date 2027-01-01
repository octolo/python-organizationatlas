import re
from copy import copy

from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin.views.main import IncorrectLookupParameters
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.html import escape, format_html, format_html_join
from django.utils.http import urlencode
from django.utils.translation import gettext_lazy as _
from django_boosted import AdminBoostModel, admin_boost_view, get_current_user
from django_boosted.admin.views.list import build_changelist
from organizationatlas.helpers import call_zone_action, get_organizationatlas_providers
from organizationatlas.providers import get_zone_actions
from virtualqueryset.queryset import VirtualQuerySet

from .history import with_history

from ..category_names import category_name
from ..fields import RichTextField
from ..forms.organization import (
    ADD_ORGANIZATION_DATA_READONLY,
    OrganizationHistoryForm,
    OrganizationRefreshForm,
    add_organization_data_form,
    organization_actions_form,
    reference_data_type,
)
from ..reference_codes import normalize_reference_code
from ..services.actions import organization_action_choices, zone_action_saver
from ..services.test_organizations import TEST_ORGANIZATIONS, create_test_organizations
from ..services.documents import save_zone_action_documents
from ..services.events import save_zone_action_events
from ..services.organization_matches import match_organization
from ..services.persons import save_zone_action_persons
from ..services.history import load_history_from_providers
from ..services.identity import identity_search_warning, save_identity_candidates, search_identity_candidates
from ..services.refresh import preferred_data, refresh_from_providers
from ..task.actions import enqueue_run_organization_actions
from ..task.history import enqueue_load_one_organization_history
from ..task.refresh import enqueue_refresh_one_organization
from ..models.data import OrganizationAtlasData, OrganizationAtlasDataType
from ..models.organization import ORGANIZATIONATLAS_FIELDS_ORGANIZATION, OrganizationAtlasOrganization
from ..models.reference import OrganizationAtlasReference
from ..models.source import (
    ORGANIZATIONATLAS_FIELDS_AUDIT,
    ORGANIZATIONATLAS_FIELDS_SOURCE,
    USER_COUNTRY_CODE,
)
from ..managers.timeline import TimelineQuerySet
from ..models.virtuals.organization import OrganizationAtlasVirtualOrganization
from ..visual_identity import VISUAL_IDENTITY_DATA_TYPES
from .address import OrganizationAtlasAddressInline
from .timeline import (
    TIMELINE_PAGE_SIZE,
    timeline_groups,
    timeline_order,
    timeline_page_entries,
    timeline_queryset,
)
from .data import OrganizationAtlasDataInline
from .feature import OrganizationAtlasFeatureManagerInline
from .integration import OrganizationAtlasOrganizationIntegrationInline
from .related_object import OrganizationAtlasRelatedObjectInline
from .relation import OrganizationAtlasOrganizationRelationInline
from .party import OrganizationAtlasPartyRoleInline
from .stakeholder import OrganizationAtlasStakeholderRelationInline

_ASSOCIATED_DATA = _("Associated data")
_ACTIONS = _("Actions")
_RUN_SELECTED_IDS = "ids"
_DATA_DISPLAY_FIELDS = {"preferred_data_display", "visual_identity_display"}
_HEX_COLOR = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")


def _can_load_test_organizations(request):
    return bool(settings.DEBUG) and request.user.has_perm("django_organizationatlas.add_organizationatlasorganization")


class _AddDataReferenceListAdmin:
    """Serve the add-data reference list through the reference admin filters."""

    def __init__(self, model_admin, queryset):
        self._model_admin = model_admin
        self._queryset = queryset

    def get_queryset(self, request):
        return self._queryset.all()

    def __getattr__(self, name):
        return getattr(self._model_admin, name)


def _add_data_reference_changelist(request, model_admin, queryset, list_display):
    list_admin = _AddDataReferenceListAdmin(model_admin, queryset)
    change_list_class = model_admin.get_changelist(request)
    arguments = [
        request,
        OrganizationAtlasReference,
        list_display,
        None,
        model_admin.get_list_filter(request),
        None,
        model_admin.get_search_fields(request),
        False,
        model_admin.list_per_page,
        model_admin.list_max_show_all,
        (),
        list_admin,
        model_admin.get_sortable_by(request),
        model_admin.search_help_text,
    ]
    changelist = change_list_class(*arguments)
    changelist.formset = None
    return changelist


class SameCodeFilter(admin.SimpleListFilter):
    title = _("Shared code")
    parameter_name = "shared_code"

    def lookups(self, request, model_admin):
        return (
            ("yes", _("Shared by multiple organizations")),
            ("no", _("Used by one organization")),
        )

    def queryset(self, request, queryset):
        if self.value() == "yes":
            return queryset.filter(sql_same_code_count__gt=1)
        if self.value() == "no":
            return queryset.filter(sql_same_code_count=1)
        return queryset


@admin.register(OrganizationAtlasOrganization)
class OrganizationAtlasOrganizationAdmin(with_history(AdminBoostModel)):
    list_display = [
        "denomination_display",
        "duplicate_display",
        "headquarters_address_display",
        "created_at",
    ]
    list_display_links = ["denomination_display"]
    list_filter = [SameCodeFilter, "created_at"]
    search_fields = ["denomination", "abbreviation", "code", "to_organizationatlasdata__value"]
    filter_horizontal = ["involved_access", "manager_access"]
    actions = ["run_selected_organization_actions"]
    readonly_fields = [
        "named_id",
        "uuid",
        "same_as",
        "is_duplicate",
        "visual_identity_display",
        "preferred_data_display",
        *ORGANIZATIONATLAS_FIELDS_AUDIT,
        "source_label",
    ]
    inlines = [
        OrganizationAtlasDataInline,
        OrganizationAtlasAddressInline,
        OrganizationAtlasStakeholderRelationInline,
        OrganizationAtlasPartyRoleInline,
        OrganizationAtlasFeatureManagerInline,
        OrganizationAtlasOrganizationIntegrationInline,
        OrganizationAtlasOrganizationRelationInline,
        OrganizationAtlasRelatedObjectInline,
    ]

    def has_change_permission(self, request, obj=None):
        return admin.ModelAdmin.has_change_permission(self, request, obj)

    def get_queryset(self, request):
        return super().get_queryset(request).with_headquarters().with_same_code_count()

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        match_organization(form.instance)

    @admin.display(description=_("Denomination"), ordering="denomination")
    def denomination_display(self, obj):
        return self.format_with_help_text(
            escape(obj.denomination),
            obj.code,
        )

    @admin.display(description=_("Duplicate"), ordering="is_duplicate")
    def duplicate_display(self, obj):
        url = reverse(
            "admin:django_organizationatlas_organizationatlasorganization_changelist",
            current_app=self.admin_site.name,
        )
        return format_html(
            '{} <a href="{}?{}">{}</a>',
            self.boolean_icon_html(obj.is_duplicate),
            url,
            urlencode({"code__exact": obj.code}),
            obj.sql_same_code_count,
        )

    def get_search_results(self, request, queryset, search_term):
        if isinstance(queryset, TimelineQuerySet):
            return queryset.search_text(search_term), False
        queryset, use_distinct = super().get_search_results(request, queryset, search_term)
        return queryset.distinct(), use_distinct

    def changelist_view(self, request, extra_context=None):
        response = super().changelist_view(request, extra_context)
        context = getattr(response, "context_data", None)
        if not context or "cl" not in context:
            return response
        changelist = context["cl"]
        virtual_admin = self.admin_site._registry[OrganizationAtlasVirtualOrganization]
        if (
            changelist.query.strip()
            and not changelist.result_count
            and not changelist.is_popup
            and virtual_admin.has_view_permission(request)
        ):
            url = reverse(
                "admin:django_organizationatlas_organizationatlasvirtualorganization_changelist",
                current_app=self.admin_site.name,
            )
            search_url = f"{url}?{urlencode({'q': changelist.query})}"
            messages.info(
                request,
                format_html(
                    '{} <a href="{}">{}</a>',
                    _("No organization found."),
                    search_url,
                    _("Search external organizations to create one."),
                ),
            )
        return response

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if isinstance(db_field, RichTextField):
            kwargs.setdefault("required", False)
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        if db_field.name in {"involved_access", "manager_access"}:
            kwargs["queryset"] = OrganizationAtlasReference.objects.access_options()
        return super().formfield_for_manytomany(db_field, request, **kwargs)

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj)
        inline = OrganizationAtlasDataInline(self.model, self.admin_site)
        if obj is not None and inline.has_view_or_change_permission(
            request,
            obj,
        ):
            return fieldsets
        return [
            (
                name,
                {
                    **options,
                    "fields": [field for field in options["fields"] if field not in _DATA_DISPLAY_FIELDS],
                },
            )
            for name, options in fieldsets
        ]

    def change_fieldsets(self):
        self.add_to_fieldset(
            None,
            [
                *ORGANIZATIONATLAS_FIELDS_ORGANIZATION,
                "uuid",
                "same_as",
                "is_duplicate",
                "visual_identity_display",
                "preferred_data_display",
            ],
        )
        self.add_to_fieldset(_("Access"), ["involved_access", "manager_access"])
        self.add_to_fieldset(_("Source"), ORGANIZATIONATLAS_FIELDS_SOURCE)

    @admin.display(description=_("Visual identity"))
    def visual_identity_display(self, obj):
        if not obj or not obj.pk:
            return "-"
        return _visual_identity_html(_current_visual_identity(obj))

    @admin.display(description=_("Preferred data"))
    def preferred_data_display(self, obj):
        if not obj or not obj.pk:
            return "-"
        rows = {key: row for key, row in preferred_data(obj).items() if key[1] not in VISUAL_IDENTITY_DATA_TYPES}
        if not rows:
            return "-"
        items = format_html_join(
            "",
            "<li><strong>{} / {}</strong>: {} ({})</li>",
            (
                (
                    country or "-",
                    name,
                    _preferred_data_value(row),
                    row.source_label(),
                )
                for (country, name), row in sorted(rows.items())
            ),
        )
        return format_html("<ul>{}</ul>", items)

    def headquarters_address_display(self, obj: OrganizationAtlasOrganization) -> str:
        prefetched = getattr(obj, "prefetched_headquarters", None)
        if prefetched:
            return str(prefetched[0].address)
        return "-"

    headquarters_address_display.short_description = _("Headquarters Address")

    def get_boost_object_links(self, request, obj):
        items = super().get_boost_object_links(request, obj)
        if obj is None or not self.has_change_permission(request, obj):
            return items
        for action in get_zone_actions(obj.country_code):
            items.append(
                {
                    "label": _(action["label"]),
                    "url": self._organization_admin_url(
                        "zone_action",
                        obj.pk,
                        query=urlencode({"service": action["name"]}),
                    ),
                    "dropdown": _ACTIONS,
                }
            )
        items.append(
            {
                "label": _("Search identity"),
                "url": self._organization_admin_url("search_identity", obj.pk),
                "dropdown": _ACTIONS,
            }
        )
        return items

    @admin_boost_view(
        "list",
        _("Zone action"),
        requires_object=True,
        permission="change",
        hidden=True,
    )
    def zone_action(self, request, obj):
        service = request.GET.get("service", "")
        actions = {action["name"]: action for action in get_zone_actions(obj.country_code)}
        action = actions.get(service)
        if action is None:
            messages.error(request, _("Unknown zone action."))
            return redirect(self._organization_admin_url("change", obj.pk))
        provider_kwargs = _zone_action_provider_kwargs(request)
        fields = action.get("fields") or {}
        saver = _zone_action_saver(fields)
        if request.method == "POST" and request.POST.get("action") == "save_all_zone_action_results":
            return self._save_zone_action(request, obj, service, saver, provider_kwargs)
        return _zone_action_list(request, obj, service, action, saver is not None, provider_kwargs)

    @admin_boost_view(
        "list",
        _("Search identity"),
        requires_object=True,
        permission="change",
        dropdown=_ACTIONS,
    )
    def search_identity(self, request, obj):
        if not self.has_change_permission(request, obj):
            raise PermissionDenied
        if request.method == "POST" and request.POST.get("action") == "save_selected_identity_candidates":
            return self._save_identity_candidates(request, obj)
        return _identity_search_list(request, obj)

    def _save_identity_candidates(self, request, obj):
        selected = set(request.POST.getlist("_selected_action"))
        candidates = [
            candidate for candidate in search_identity_candidates(obj) if candidate["identity_id"] in selected
        ]
        if not candidates:
            messages.error(request, _("Select at least one identity element."))
            return redirect(self._organization_admin_url("search_identity", obj.pk))
        created, skipped = save_identity_candidates(obj, candidates)
        if created:
            messages.success(
                request,
                _("Saved %(created)s identity element(s). %(skipped)s skipped.")
                % {"created": created, "skipped": skipped},
            )
        elif skipped:
            messages.warning(
                request, _("No new identity element was saved. %(skipped)s skipped.") % {"skipped": skipped}
            )
        else:
            messages.error(request, _("No identity element could be saved."))
        return redirect(self._organization_admin_url("change", obj.pk))

    @admin.action(description=_("Save selected"))
    def save_selected_identity_candidates(self, request, queryset):
        return None

    def _save_zone_action(self, request, obj, service, saver, provider_kwargs):
        if saver is None:
            messages.error(request, _("This action cannot be saved."))
            return redirect(
                self._organization_admin_url(
                    "zone_action",
                    obj.pk,
                    query=urlencode({"service": service}),
                )
            )
        save_results, saved_label, saved_model = saver
        created, updated, skipped = save_results(obj, service, **provider_kwargs)
        messages.success(
            request,
            saved_label % {"created": created, "updated": updated, "skipped": skipped},
        )
        if saved_model == "organizationatlaspartyrole":
            return redirect(self._party_role_url(obj))
        return redirect(self._organization_list_url(saved_model, obj, "organization_id"))

    @admin.action(description=_("Save all"))
    def save_all_zone_action_results(self, request, queryset):
        return None

    @admin_boost_view("adminform", _("Refresh"), permission="change", dropdown=_ACTIONS)
    def refresh(self, request, obj, form=None):
        if not self.has_change_permission(request, obj):
            raise PermissionDenied
        if request.method == "POST" and form is not None and form.is_valid():
            providers = form.cleaned_data["providers"]
            if form.cleaned_data["enqueue"]:
                try:
                    enqueue_refresh_one_organization(obj.pk, providers)
                except RuntimeError as exc:
                    messages.error(request, str(exc))
                    return {"form": form}
                messages.success(request, _("Organization refresh queued."))
            else:
                result = refresh_from_providers(obj, providers)
                for error in result["errors"]:
                    messages.warning(request, error)
                if not result["refreshed"]:
                    messages.error(request, _("Organization refresh failed."))
                    return {"form": form}
                messages.success(request, _("Organization refreshed."))
            url = reverse(
                "admin:django_organizationatlas_organizationatlasorganization_change",
                args=[obj.pk],
            )
            return {"redirect_url": url}
        return {"form": OrganizationRefreshForm()}

    @admin_boost_view("adminform", _("Load history"), permission="change", dropdown=_ACTIONS)
    def load_history(self, request, obj, form=None):
        if not self.has_change_permission(request, obj):
            raise PermissionDenied
        if request.method == "POST" and form is not None and form.is_valid():
            providers = form.cleaned_data["providers"]
            if form.cleaned_data["enqueue"]:
                try:
                    enqueue_load_one_organization_history(obj.pk, providers)
                except RuntimeError as exc:
                    messages.error(request, str(exc))
                    return {"form": form}
                messages.success(request, _("Organization history load queued."))
            else:
                result = load_history_from_providers(obj, providers)
                for error in result["errors"]:
                    messages.warning(request, error)
                if not result["processed"]:
                    messages.error(request, _("Organization history load failed."))
                    return {"form": form}
                messages.success(request, _("Organization history loaded."))
            url = reverse(
                "admin:django_organizationatlas_organizationatlasorganization_change",
                args=[obj.pk],
            )
            return {"redirect_url": url}
        return {"form": OrganizationHistoryForm()}

    @admin_boost_view("adminform", _("Run actions"), permission="change", dropdown=_ACTIONS)
    def run_actions(self, request, obj, form=None):
        if not self.has_change_permission(request, obj):
            raise PermissionDenied
        if request.method == "POST" and form is not None and form.is_valid():
            try:
                enqueue_run_organization_actions(obj.pk, form.selected_actions())
            except (RuntimeError, ValueError) as exc:
                messages.error(request, str(exc))
                return {"form": form, "save_label": _("Run")}
            messages.success(request, _("Selected actions queued."))
            url = reverse(
                "admin:django_organizationatlas_organizationatlasorganization_change",
                args=[obj.pk],
            )
            return {"redirect_url": url}
        return {
            "form": organization_actions_form(obj.country_code),
            "save_label": _("Run"),
        }

    @admin.action(description=_("Run actions"), permissions=["change"])
    def run_selected_organization_actions(self, request, queryset):
        ids = ",".join(str(pk) for pk in queryset.values_list("pk", flat=True))
        return redirect(
            self._organization_admin_url(
                "run_selected_actions",
                query=urlencode({_RUN_SELECTED_IDS: ids}),
            )
        )

    @admin_boost_view(
        "adminform",
        _("Run actions"),
        permission="change",
        hidden=True,
        requires_object=False,
    )
    def run_selected_actions(self, request, form=None):
        if not self.has_change_permission(request):
            raise PermissionDenied
        organizations = self._selected_organizations(request)
        list_url = reverse("admin:django_organizationatlas_organizationatlasorganization_changelist")
        if not organizations:
            messages.error(request, _("Select at least one organization."))
            return redirect(list_url)
        country_codes = [organization.country_code for organization in organizations]
        if request.method == "POST" and form is not None and form.is_valid():
            selected = form.selected_actions()
            queued = 0
            for organization in organizations:
                allowed = {name for name, _label in organization_action_choices(organization.country_code)}
                actions = [name for name in selected if name in allowed]
                if not actions:
                    continue
                try:
                    enqueue_run_organization_actions(organization.pk, actions)
                except (RuntimeError, ValueError) as exc:
                    messages.error(request, f"{organization}: {exc}")
                    continue
                queued += 1
            if queued:
                messages.success(
                    request,
                    _("Selected actions queued for %(count)s organization(s).") % {"count": queued},
                )
            return {"redirect_url": list_url}
        return {
            "form": organization_actions_form(country_codes=country_codes),
            "save_label": _("Run"),
        }

    def _selected_organizations(self, request):
        raw_ids = request.GET.get(_RUN_SELECTED_IDS) or request.POST.get(_RUN_SELECTED_IDS) or ""
        ids = []
        for value in raw_ids.split(","):
            try:
                ids.append(int(value))
            except (TypeError, ValueError):
                continue
        if not ids:
            return []
        return list(self.get_queryset(request).filter(pk__in=ids))

    @admin_boost_view(
        "confirm",
        _("Load test organizations"),
        permission=_can_load_test_organizations,
        requires_object=False,
    )
    def load_test_organizations(self, request, confirmed=False):
        if not _can_load_test_organizations(request):
            raise PermissionDenied
        list_url = reverse("admin:django_organizationatlas_organizationatlasorganization_changelist")
        if not confirmed:
            return {
                "confirm": _(
                    "Create the %(count)s test organizations from public identifiers? "
                    "Existing organizations are skipped. Actions are not run."
                )
                % {"count": len(TEST_ORGANIZATIONS)},
                "confirm_class": "primary",
            }
        result = create_test_organizations()
        if result["created"]:
            messages.success(
                request,
                _("Created %(count)s test organization(s).") % {"count": len(result["created"])},
            )
        if result["skipped"]:
            messages.info(
                request,
                _("Skipped %(count)s organization(s) already stored.") % {"count": len(result["skipped"])},
            )
        if result["missing"]:
            messages.warning(
                request,
                _("No provider result for: %(codes)s") % {"codes": ", ".join(result["missing"])},
            )
        for error in result["errors"]:
            messages.warning(request, error)
        return redirect(list_url)

    @admin_boost_view(
        "message",
        _("Timeline"),
        template_name="django_organizationatlas/timeline.html",
    )
    def timeline(self, request, obj):
        try:
            changelist = self._timeline_changelist(request, obj)
        except IncorrectLookupParameters:
            return HttpResponseBadRequest(_("Invalid list filter parameters."))
        order = timeline_order(request.GET.get("order"))
        page_num = changelist.page_num
        has_next = page_num < changelist.paginator.num_pages
        groups = timeline_groups(timeline_page_entries(obj, changelist.result_list))
        payload = {
            "cl": changelist,
            "media": self.media,
            "action_form": None,
            "actions_on_top": False,
            "actions_on_bottom": False,
            "groups": groups,
            "order": order,
            "search": changelist.query,
            "order_asc_url": self._timeline_query(request, order="asc"),
            "order_desc_url": self._timeline_query(request, order="desc"),
            "previous_page_url": (changelist.get_query_string({"p": page_num - 1}) if page_num > 1 else ""),
            "next_page_url": (
                self._timeline_query(request, order=order, page=page_num + 1, partial=True) if has_next else ""
            ),
        }
        if request.GET.get("partial"):
            response = HttpResponse(
                render_to_string(
                    "django_organizationatlas/timeline_groups.html",
                    payload,
                    request=request,
                )
            )
            response["X-Timeline-Next"] = payload["next_page_url"]
            return response
        return payload

    def _timeline_changelist(self, request, organization):
        model_admin = copy(self)
        model_admin.search_fields = ("entry_type", "source", "kind")
        model_admin.list_filter = ("start_at",)
        model_admin.date_hierarchy = "start_at"
        model_admin.list_per_page = TIMELINE_PAGE_SIZE
        model_admin.list_display = ("start_at",)
        model_admin.list_display_links = None
        model_admin.show_full_result_count = False
        return build_changelist(
            request=request,
            model_admin=model_admin,
            queryset=timeline_queryset(organization, timeline_order(request.GET.get("order"))),
            list_display=model_admin.list_display,
            list_filter=model_admin.list_filter,
            search_fields=model_admin.search_fields,
        )

    @admin_boost_view("redirect", _("Data"), dropdown=_ASSOCIATED_DATA)
    def list_data(self, request, obj):
        url = reverse("admin:django_organizationatlas_organizationatlasorganizationdata_changelist")
        return f"{url}?object_id={obj.pk}"

    @admin_boost_view("redirect", _("Address"), dropdown=_ASSOCIATED_DATA)
    def list_address(self, request, obj):
        url = reverse("admin:django_organizationatlas_organizationatlasaddress_changelist")
        return f"{url}?organization_id={obj.pk}&content_type__model=organizationatlasorganization"

    @admin_boost_view("redirect", _("Relations"), dropdown=_ASSOCIATED_DATA)
    def list_relations(self, request, obj):
        url = reverse("admin:django_organizationatlas_organizationatlasorganizationrelation_changelist")
        return f"{url}?from_organization_id={obj.pk}"

    @admin_boost_view("redirect", _("Events"), dropdown=_ASSOCIATED_DATA)
    def list_events(self, request, obj):
        return self._organization_list_url("organizationatlasevent", obj, "organization_id")

    @admin_boost_view("redirect", _("Documents"), dropdown=_ASSOCIATED_DATA)
    def list_documents(self, request, obj):
        return self._organization_list_url("organizationatlasdocument", obj, "organization_id")

    @admin_boost_view("redirect", _("Persons"), dropdown=_ASSOCIATED_DATA)
    def list_persons(self, request, obj):
        return self._party_role_url(obj)

    @admin_boost_view("redirect", _("Person addresses"), dropdown=_ASSOCIATED_DATA)
    def list_person_addresses(self, request, obj):
        url = reverse("admin:django_organizationatlas_organizationatlasaddress_changelist")
        return f"{url}?organization_id={obj.pk}&content_type__model=organizationatlasperson"

    @admin_boost_view("redirect", _("Stakeholders"), dropdown=_ASSOCIATED_DATA)
    def list_stakeholders(self, request, obj):
        return self._organization_list_url(
            "organizationatlasstakeholderrelation",
            obj,
            "to_organization_id",
        )

    @admin_boost_view("redirect", _("Feature managers"), dropdown=_ASSOCIATED_DATA)
    def list_feature_managers(self, request, obj):
        return self._organization_list_url("organizationatlasfeaturemanager", obj, "organization_id")

    @admin_boost_view("redirect", _("Integrations"), dropdown=_ASSOCIATED_DATA)
    def list_integrations(self, request, obj):
        return self._organization_list_url(
            "organizationatlasorganizationintegration",
            obj,
            "organization_id",
        )

    @admin_boost_view("redirect", _("Integration values"), dropdown=_ASSOCIATED_DATA)
    def list_integration_values(self, request, obj):
        return self._organization_list_url(
            "organizationatlasorganizationintegrationvalue",
            obj,
            "organization_integration__organization_id",
        )

    @admin_boost_view("redirect", _("Related objects"), dropdown=_ASSOCIATED_DATA)
    def list_related_objects(self, request, obj):
        return self._organization_list_url("organizationatlasrelatedobject", obj, "organization_id")

    @admin_boost_view("redirect", _("Extraction proposals"), dropdown=_ASSOCIATED_DATA)
    def list_extraction_proposals(self, request, obj):
        return self._organization_list_url(
            "organizationatlasextractionproposal",
            obj,
            "organization_id",
        )

    @admin_boost_view("message", _("Search Organization"))
    def search_organization(self, request):
        return redirect("admin:django_organizationatlas_organizationatlasvirtualorganization_changelist")

    def _timeline_query(self, request, order="asc", page=None, partial=False):
        params = request.GET.copy()
        params.pop("page", None)
        params.pop("p", None)
        params.pop("partial", None)
        if timeline_order(order) == "desc":
            params["order"] = "desc"
        else:
            params.pop("order", None)
        if page:
            params["p"] = page
        if partial:
            params["partial"] = "1"
        encoded = params.urlencode()
        return f"?{encoded}" if encoded else "?"

    def _party_role_url(self, obj):
        url = self._organization_list_url("organizationatlaspartyrole", obj, "subject_object_id")
        return f"{url}&subject_content_type__model=organizationatlasorganization"

    def _organization_list_url(self, model_name, obj, lookup):
        url = reverse(f"admin:django_organizationatlas_{model_name}_changelist")
        return f"{url}?{lookup}={obj.pk}"

    def _organization_admin_url(self, name, *args, query=None):
        opts = self.model._meta
        url = reverse(
            f"admin:{opts.app_label}_{opts.model_name}_{name}",
            args=args,
            current_app=self.admin_site.name,
        )
        if query:
            return f"{url}?{query}"
        return url

    def _deny_data_change(self, request, obj):
        if self.has_change_permission(request, obj):
            return None
        messages.error(request, _("You do not have permission to add data."))
        return redirect(self._organization_admin_url("change", obj.pk))

    def _save_added_data(
        self,
        request,
        obj,
        *,
        data_type_name,
        value,
        file=None,
        value_type="str",
        main=False,
        valid_from=None,
        valid_to=None,
        reference=None,
    ):
        max_length = OrganizationAtlasDataType._meta.get_field("data_type").max_length
        if len(data_type_name) > max_length:
            messages.error(request, _("Data type name is too long."))
            return None
        try:
            data_type = (
                OrganizationAtlasDataType.objects.for_reference(reference)
                if reference
                else OrganizationAtlasDataType.for_key(
                    data_type_name,
                    value_type,
                )
            )
        except (ValueError, ValidationError) as exc:
            messages.error(request, str(exc))
            return None
        row = OrganizationAtlasData(
            organization=obj,
            data_type=data_type,
            value=value,
            file=file,
            main=main,
            valid_from=valid_from,
            valid_to=valid_to,
        )
        user = get_current_user()
        if user is not None and user.is_authenticated and user.pk:
            row.source = row._manual_source(user)
            row.country_code = USER_COUNTRY_CODE
        try:
            row.clean()
            normalize = reference is None or (
                reference.category.name == category_name(data_type_name)
                and not reference.default_value
                and normalize_reference_code(value) == reference.code
            )
            row.save(normalize_reference=normalize)
        except ValidationError as exc:
            for message in exc.messages:
                messages.error(request, message)
            return None
        except IntegrityError:
            messages.error(
                request,
                _("An open data of this type already exists for this organization."),
            )
            return None
        if reference is not None:
            row.reference.add(reference)
        messages.success(request, _("Data added."))
        return self._organization_admin_url("change", obj.pk)

    @admin_boost_view(
        "list",
        _("Add data"),
        requires_object=True,
        permission="change",
        dropdown=_ACTIONS,
    )
    def add_data_references(self, request, obj):
        denied = self._deny_data_change(request, obj)
        if denied is not None:
            return denied
        queryset = OrganizationAtlasReference.objects.select_related("category")
        reference_admin = self.admin_site._registry[OrganizationAtlasReference]

        def reference_code(reference):
            return reference.display_code

        reference_code.short_description = _("Code")

        def reference_description(reference):
            return reference.description

        reference_description.short_description = _("Description")

        def reference_category(reference):
            return str(reference.category) if reference.category_id else ""

        reference_category.short_description = _("Category")

        def add_reference_button(reference):
            url = self._organization_admin_url(
                "add_reference_data",
                obj.pk,
                query=f"reference={reference.pk}",
            )
            return format_html('<a class="button" href="{}">{}</a>', url, _("Add"))

        add_reference_button.short_description = _("Add")

        list_display = [
            reference_code,
            reference_description,
            reference_category,
            add_reference_button,
        ]
        return {
            "queryset": queryset,
            "list_display": list_display,
            "cl": _add_data_reference_changelist(
                request,
                reference_admin,
                queryset,
                list_display,
            ),
            "actions_on_top": False,
            "actions_on_bottom": False,
        }

    @admin_boost_view(
        "adminform",
        _("Add"),
        requires_object=True,
        permission="change",
        hidden=True,
    )
    def add_reference_data(self, request, obj, form=None):
        denied = self._deny_data_change(request, obj)
        if denied is not None:
            return denied
        try:
            reference_id = int(request.GET.get("reference") or "")
        except (TypeError, ValueError):
            reference_id = None
        reference = None
        if reference_id is not None:
            reference = (
                OrganizationAtlasReference.objects.select_related(
                    "category",
                    "source_category",
                )
                .with_usage_count()
                .filter(pk=reference_id)
                .first()
            )
        list_url = self._organization_admin_url("add_data_references", obj.pk)
        if reference is None:
            messages.error(request, _("Unknown reference."))
            return redirect(list_url)
        if request.method == "POST" and form is not None and form.is_valid():
            data_type_name, value_type = reference_data_type(reference)
            saved_url = self._save_added_data(
                request,
                obj,
                data_type_name=data_type_name,
                value=form.cleaned_data.get("value", ""),
                file=form.cleaned_data.get("file"),
                value_type=value_type,
                main=form.cleaned_data.get("main", False),
                valid_from=form.cleaned_data["valid_from"],
                valid_to=form.cleaned_data["valid_to"],
                reference=reference,
            )
            return {"redirect_url": saved_url or list_url}
        add_form = add_organization_data_form(reference)
        return {
            "form": add_form,
            "readonly_fields": ADD_ORGANIZATION_DATA_READONLY,
            "has_file_field": add_form.is_multipart(),
        }


def _preferred_data_value(row):
    if not row.file:
        return row.value
    name = row.file.name.lower()
    if name.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".svg")):
        return format_html(
            '<img src="{}" alt="" style="max-height:48px;max-width:160px;vertical-align:middle"> {}',
            row.file.url,
            row.file.name,
        )
    return row.file.name


def _current_visual_identity(organization):
    country = organization.country_code or ""
    selected = {}
    for (row_country, name), row in preferred_data(organization).items():
        if name not in VISUAL_IDENTITY_DATA_TYPES:
            continue
        current = selected.get(name)
        if current is None or _visual_identity_country_rank(row_country, country) > _visual_identity_country_rank(
            current.country_code,
            country,
        ):
            selected[name] = row
    return selected


def _visual_identity_country_rank(row_country, organization_country):
    if row_country == organization_country:
        return 2
    if row_country == USER_COUNTRY_CODE:
        return 1
    return 0


def _visual_identity_html(rows):
    if not rows:
        return "-"
    logo = rows.get("visual_identity_logo")
    favicon = rows.get("visual_identity_favicon")
    primary = rows.get("visual_identity_primary_color")
    secondary = rows.get("visual_identity_secondary_color")
    font = rows.get("visual_identity_font")
    parts = []
    if favicon and favicon.file:
        parts.append(
            format_html(
                '<img src="{}" alt="{}" style="width:32px;height:32px;object-fit:contain;'
                'border:1px solid #ddd;background:#fff;padding:2px">',
                favicon.file.url,
                _("Favicon"),
            )
        )
    if logo and logo.file:
        parts.append(
            format_html(
                '<img src="{}" alt="{}" style="display:block;max-height:72px;max-width:280px;'
                'height:auto;width:auto;object-fit:contain">',
                logo.file.url,
                _("Logo"),
            )
        )
    colors = []
    primary_value = (primary.value if primary else "").strip()
    secondary_value = (secondary.value if secondary else "").strip()
    if primary_value:
        colors.append(_visual_identity_color(_("Primary color"), primary_value))
    if secondary_value and secondary_value.lower() != primary_value.lower():
        colors.append(_visual_identity_color(_("Secondary color"), secondary_value))
    if font and font.file:
        colors.append(
            format_html(
                '<a href="{}">{}</a>',
                font.file.url,
                font.file.name.rsplit("/", 1)[-1],
            )
        )
    if colors:
        parts.append(
            format_html(
                '<div style="display:flex;flex-direction:column;gap:6px">{}</div>',
                format_html_join("", "{}", ((item,) for item in colors)),
            )
        )
    if not parts:
        return "-"
    return format_html(
        '<div style="display:flex;flex-wrap:wrap;align-items:center;gap:16px;padding:4px 0">{}</div>',
        format_html_join("", "{}", ((part,) for part in parts)),
    )


def _visual_identity_color(label, value):
    if _HEX_COLOR.fullmatch(value):
        return format_html(
            '<span style="display:inline-flex;align-items:center;gap:8px">'
            '<span style="display:inline-block;width:1.25em;height:1.25em;background:{};'
            'border:1px solid #ccc;border-radius:3px"></span>'
            "<span>{} {}</span></span>",
            value,
            label,
            value,
        )
    return format_html("<span>{} {}</span>", label, value)


def _identity_search_list(request, obj):
    rows = []
    for item in search_identity_candidates(obj):
        row = OrganizationAtlasOrganization(denomination=obj.denomination)
        row.pk = item["identity_id"]
        row.identity_id = item["identity_id"]
        row.identity_image_url = item.get("image_url") or ""
        row.identity_page_url = item.get("page_url") or ""
        row.identity_kind = item.get("kind") or ""
        row.identity_value = item.get("value") or ""
        rows.append(row)
    warning = identity_search_warning(obj)
    if warning:
        messages.warning(request, _(warning))

    labels = {
        "logo": _("Logo"),
        "favicon": _("Favicon"),
        "primary_color": _("Primary color"),
        "secondary_color": _("Secondary color"),
    }

    def kind_display(item):
        return labels.get(item.identity_kind, item.identity_kind or "-")

    kind_display.short_description = _("Element")

    def value_display(item):
        if item.identity_kind in {"logo", "favicon"}:
            if not item.identity_image_url:
                return "-"
            preview = format_html(
                '<img src="{}" alt="" style="display:block;max-height:64px;'
                'max-width:240px;height:auto;width:auto;object-fit:contain">',
                item.identity_image_url,
            )
            if item.identity_page_url:
                return format_html('<a href="{}">{}</a>', item.identity_page_url, preview)
            return preview
        if item.identity_kind in {"primary_color", "secondary_color"} and item.identity_value:
            return format_html(
                '<span style="display:inline-block;width:1em;height:1em;background:{};'
                'border:1px solid #ccc;vertical-align:middle"></span> {}',
                item.identity_value,
                item.identity_value,
            )
        return item.identity_value or "-"

    value_display.short_description = _("Value")

    return {
        "title": _("Search identity"),
        "queryset": VirtualQuerySet(model=OrganizationAtlasOrganization, data=rows),
        "list_display": [
            "action_checkbox",
            kind_display,
            value_display,
        ],
        "list_display_links": ("kind_display",),
        "actions": [OrganizationAtlasOrganizationAdmin.save_selected_identity_candidates],
        "actions_on_top": True,
        "actions_on_bottom": False,
    }


def _zone_action_saver(fields):
    saver = zone_action_saver(fields)
    if saver is save_zone_action_events:
        return (
            saver,
            _("Saved %(created)s events. %(updated)s updated. %(skipped)s already stored."),
            "organizationatlasevent",
        )
    if saver is save_zone_action_documents:
        return (
            saver,
            _("Saved %(created)s documents. %(updated)s updated. %(skipped)s already stored."),
            "organizationatlasdocument",
        )
    if saver is save_zone_action_persons:
        return (
            saver,
            _("Saved %(created)s persons. %(updated)s updated. %(skipped)s already stored."),
            "organizationatlaspartyrole",
        )
    return None


def _zone_action_row(item, index, service):
    row = OrganizationAtlasOrganization(
        denomination=str(item.get("title") or item.get("reference") or service),
    )
    row.pk = index
    row.action_officer = _zone_action_officer(item)
    row.action_title = str(item.get("role") or item.get("title") or "")
    row.action_date = item.get("date") or ""
    if service in _PERSON_ZONE_SERVICES:
        row.action_valid_from = item.get("valid_from") or item.get("date") or ""
    else:
        row.action_valid_from = item.get("valid_from") or ""
    row.action_valid_to = item.get("valid_to") or ""
    row.action_birth_date = item.get("birth_date") or ""
    row.action_resume = item.get("resume") or item.get("description") or ""
    row.action_backend = item.get("backend_name") or item.get("backend") or ""
    row.action_url = item.get("file_url") or item.get("url") or ""
    return row


def _zone_title_link(item):
    if item.action_url:
        return format_html(
            '<a href="{}">{}</a>',
            item.action_url,
            item.denomination,
        )
    return item.denomination


def _zone_display_officer(item):
    return item.action_officer


def _zone_display_title(item):
    return item.action_title


def _zone_display_date(item):
    return item.action_date


def _zone_display_valid_from(item):
    return item.action_valid_from


def _zone_display_valid_to(item):
    return item.action_valid_to


def _zone_display_birth_date(item):
    return item.action_birth_date


def _zone_display_resume(item):
    return item.action_resume


def _zone_display_backend(item):
    return item.action_backend


_zone_title_link.__name__ = "title_link"
_zone_display_officer.__name__ = "action_officer"
_zone_display_title.__name__ = "action_title"
_zone_display_date.__name__ = "action_date"
_zone_display_valid_from.__name__ = "action_valid_from"
_zone_display_valid_to.__name__ = "action_valid_to"
_zone_display_birth_date.__name__ = "action_birth_date"
_zone_display_resume.__name__ = "action_resume"
_zone_display_backend.__name__ = "action_backend"

_zone_display_officer.short_description = _("Officer")
_zone_display_title.short_description = _("Title")
_zone_display_date.short_description = _("Date")
_zone_display_valid_from.short_description = _("Valid from")
_zone_display_valid_to.short_description = _("Valid to")
_zone_display_birth_date.short_description = _("Birth date")
_zone_display_resume.short_description = _("Resume")
_zone_display_backend.short_description = _("Source")


def _zone_action_columns(service, action, rows):
    fields = action.get("fields") or {}
    if service in _PERSON_ZONE_SERVICES:
        columns = [_zone_display_officer]
        if service == "get_organization_officers":
            columns.append(_zone_display_title)
        columns.extend([_zone_display_valid_from, _zone_display_valid_to, _zone_display_birth_date])
        if service == "get_ultimate_beneficial_owners":
            columns.append(_zone_display_resume)
        columns.append(_zone_display_backend)
        return columns
    _zone_title_link.short_description = _(action["label"])
    return [
        _zone_title_link,
        *_available_date_columns(
            rows,
            _zone_display_date,
            _zone_display_valid_from,
            *([_zone_display_valid_to] if "valid_to" in fields or any(row.action_valid_to for row in rows) else []),
            *([_zone_display_birth_date] if "birth_date" in fields else []),
        ),
        _zone_display_resume,
        _zone_display_backend,
    ]


def _zone_action_list(request, obj, service, action, can_save, provider_kwargs):
    rows = []
    provider_errors: list[str] = []
    for index, item in enumerate(
        call_zone_action(service, obj.code, obj.country_code, errors=provider_errors, **provider_kwargs),
        start=1,
    ):
        rows.append(_zone_action_row(item, index, service))
    for error in provider_errors:
        messages.warning(request, error)
    return {
        "title": _(action["label"]),
        "queryset": VirtualQuerySet(model=OrganizationAtlasOrganization, data=rows),
        "list_display": _zone_action_columns(service, action, rows),
        "list_filter": [_zone_action_backend_filter(obj.country_code)],
        "actions": [OrganizationAtlasOrganizationAdmin.save_all_zone_action_results] if can_save else [],
        "actions_on_top": True,
        "actions_on_bottom": False,
    }


_PERSON_ZONE_SERVICES = frozenset({"get_organization_officers", "get_ultimate_beneficial_owners"})


def _available_date_columns(rows, *columns):
    shown = []
    for column in columns:
        attr = column.__name__
        if any(getattr(row, attr, "") for row in rows):
            shown.append(column)
    return shown


def _zone_action_officer(item: dict) -> str:
    name = f"{item.get('first_name') or ''} {item.get('last_name') or ''}".strip()
    return name or str(item.get("entity_name") or item.get("denomination") or "")


def _zone_action_provider_kwargs(request):
    backend = request.GET.get("bck")
    if backend:
        return {"backend": backend}
    return {"first": True}


def _zone_action_backend_filter(country_code):
    class ZoneActionBackendFilter(admin.SimpleListFilter):
        title = _("Provider")
        parameter_name = "bck"

        def __init__(self, request, params, model, model_admin):
            # The zone action keeps `service` in the query string.
            params.pop("service", None)
            super().__init__(request, params, model, model_admin)

        def lookups(self, request, model_admin):
            service = request.GET.get("service")
            providers = get_organizationatlas_providers(
                attribute_search={"geo_code": country_code},
                format="python",
            )
            return [
                (provider.name, provider.display_name or provider.name)
                for provider in providers
                if not service or provider.is_service_implemented(service)
            ]

        def queryset(self, request, queryset):
            return queryset

    return ZoneActionBackendFilter
