from django.contrib import admin
from django.urls import reverse
from django.utils.html import escape, format_html_join
from django.utils.translation import gettext_lazy as _
from django_boosted.admin.format import boolean_icon_html, format_with_help_text

from ..models.document import OrganizationAtlasDocument
from .history import with_history
from ..models.source import ORGANIZATIONATLAS_FIELDS_AUDIT
from ..models.temporal import ORGANIZATIONATLAS_FIELDS_TEMPORAL


@admin.register(OrganizationAtlasDocument)
class OrganizationDocumentAdmin(with_history(admin.ModelAdmin)):
    list_display = [
        "title_display",
        "organization_display",
        "date",
        "valid_from",
        "has_event",
        "created_at",
    ]
    list_display_links = ["title_display"]
    list_filter = [
        "source",
        "country_code",
        "document_type",
        "date",
        "valid_from",
        "created_at",
    ]
    search_fields = ["organization__denomination", "title", "document_type", "resume", "source"]
    readonly_fields = [*ORGANIZATIONATLAS_FIELDS_AUDIT, "source_label", "has_event"]
    raw_id_fields = ["organization"]

    fieldsets = (
        (
            _("Document"),
            {
                "fields": (
                    "organization",
                    "source_label",
                    "document_type",
                    "title",
                    "date",
                    *ORGANIZATIONATLAS_FIELDS_TEMPORAL,
                    "file",
                    "has_event",
                )
            },
        ),
        (_("Resume"), {"fields": ("resume",)}),
        (_("Search data"), {"fields": ("search_data",)}),
        (
            _("Metadata"),
            {"fields": ("metadata", *ORGANIZATIONATLAS_FIELDS_AUDIT), "classes": ("collapse",)},
        ),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("organization").with_has_event().prefetch_related("events")

    @admin.display(description=_("Title"), ordering="title")
    def title_display(self, obj):
        return format_with_help_text(escape(obj.title), obj.document_type)

    @admin.display(description=_("Organization"), ordering="organization__denomination")
    def organization_display(self, obj):
        organization = obj.organization.denomination if obj.organization_id else ""
        return format_with_help_text(escape(organization), obj.source_label())

    @admin.display(description=_("Event"), ordering="sql_has_event")
    def has_event(self, obj):
        events = list(obj.events.all()) if obj and obj.pk else []
        if not events:
            return boolean_icon_html(False)
        return format_html_join(
            ", ",
            '<a href="{}">{}</a>',
            (
                (
                    reverse(
                        "admin:django_organizationatlas_organizationatlasevent_change",
                        args=[event.pk],
                    ),
                    event.title or str(event),
                )
                for event in events
            ),
        )
