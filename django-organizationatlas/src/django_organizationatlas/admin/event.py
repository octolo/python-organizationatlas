from django.contrib import admin
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.html import escape
from django.utils.translation import gettext_lazy as _
from django_boosted import AdminBoostModel, admin_boost_view
from django_boosted.admin.format import format_with_help_text

from ..models.event import OrganizationAtlasEvent
from .extraction import OrganizationAtlasExtractionProposalInline
from .history import with_history
from ..models.source import ORGANIZATIONATLAS_FIELDS_AUDIT
from ..models.temporal import ORGANIZATIONATLAS_FIELDS_TEMPORAL


@admin.register(OrganizationAtlasEvent)
class OrganizationEventAdmin(with_history(AdminBoostModel)):
    list_display = [
        "title_display",
        "organization_display",
        "date",
        "valid_from",
        "created_at",
    ]
    list_display_links = ["title_display"]
    list_filter = [
        "source",
        "country_code",
        "event_type",
        "date",
        "valid_from",
        "created_at",
    ]
    search_fields = ["organization__denomination", "title", "event_type", "description", "search_data", "source", "url"]
    readonly_fields = [*ORGANIZATIONATLAS_FIELDS_AUDIT, "source_label", "search_data"]
    raw_id_fields = ["organization", "document"]
    actions = ["extract_selected_events", "extract_selected_events_with_erase"]
    inlines = [OrganizationAtlasExtractionProposalInline]

    fieldsets = (
        (
            _("Event"),
            {
                "fields": (
                    "organization",
                    "source_label",
                    "event_type",
                    "title",
                    "date",
                    *ORGANIZATIONATLAS_FIELDS_TEMPORAL,
                    "url",
                    "document",
                )
            },
        ),
        (_("Description"), {"fields": ("description",)}),
        (_("Search data"), {"fields": ("search_data",)}),
        (
            _("Metadata"),
            {"fields": ("metadata", *ORGANIZATIONATLAS_FIELDS_AUDIT), "classes": ("collapse",)},
        ),
    )

    @admin.action(description=_("Extract"))
    def extract_selected_events(self, request, queryset):
        from ..services.extraction import extract_events

        count = extract_events(queryset, force=True)
        self.message_user(request, _("Extracted %(count)s event(s).") % {"count": count})

    @admin.action(description=_("Extract with erase"))
    def extract_selected_events_with_erase(self, request, queryset):
        from ..services.extraction import extract_events

        count = extract_events(queryset, force=True, erase=True)
        self.message_user(request, _("Extracted %(count)s event(s).") % {"count": count})

    @admin_boost_view(
        "confirm",
        _("Extract"),
        requires_object=True,
        permission="change",
    )
    def extract(self, request, obj, confirmed=False):
        from ..services.extraction import extract_stored_event, reset_event_extraction

        if confirmed:
            if request.POST.get("action") == "erase":
                reset_event_extraction(obj)
            extract_stored_event(obj, force=True)
            self.message_user(request, _("Event extracted."))
            return redirect(
                reverse(
                    "admin:django_organizationatlas_organizationatlasevent_change",
                    args=[obj.pk],
                )
            )
        return {
            "confirm": _("Extract this event?"),
            "extra_confirms": [{"action": "erase", "label": _("Confirm with erase")}],
        }

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("organization")

    @admin.display(description=_("Title"), ordering="title")
    def title_display(self, obj):
        return format_with_help_text(escape(obj.title), obj.event_type)

    @admin.display(description=_("Organization"), ordering="organization__denomination")
    def organization_display(self, obj):
        organization = obj.organization.denomination if obj.organization_id else ""
        return format_with_help_text(escape(organization), obj.source_label())
