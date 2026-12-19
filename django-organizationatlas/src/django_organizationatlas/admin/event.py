from django.contrib import admin
from django.utils.html import escape
from django.utils.translation import gettext_lazy as _
from django_boosted.admin.format import format_with_help_text

from ..models.event import OrganizationAtlasEvent
from .history import with_history
from ..models.source import ORGANIZATIONATLAS_FIELDS_AUDIT
from ..models.temporal import ORGANIZATIONATLAS_FIELDS_TEMPORAL


@admin.register(OrganizationAtlasEvent)
class OrganizationEventAdmin(with_history(admin.ModelAdmin)):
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
    search_fields = ["organization__denomination", "title", "event_type", "source", "url"]
    readonly_fields = [*ORGANIZATIONATLAS_FIELDS_AUDIT, "source_label"]
    raw_id_fields = ["organization", "document"]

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
        (
            _("Metadata"),
            {"fields": ("metadata", *ORGANIZATIONATLAS_FIELDS_AUDIT), "classes": ("collapse",)},
        ),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("organization")

    @admin.display(description=_("Title"), ordering="title")
    def title_display(self, obj):
        return format_with_help_text(escape(obj.title), obj.event_type)

    @admin.display(description=_("Organization"), ordering="organization__denomination")
    def organization_display(self, obj):
        organization = obj.organization.denomination if obj.organization_id else ""
        return format_with_help_text(escape(organization), obj.source_label())
