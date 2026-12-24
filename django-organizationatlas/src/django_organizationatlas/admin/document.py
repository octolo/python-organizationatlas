from django.contrib import admin
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.html import escape, format_html_join
from django.utils.translation import gettext_lazy as _
from django_boosted import AdminBoostModel, admin_boost_view
from django_boosted.admin.format import boolean_icon_html, format_with_help_text

from ..models.document import OrganizationAtlasDocument
from .extraction import OrganizationAtlasExtractionProposalInline
from .history import with_history
from ..models.source import ORGANIZATIONATLAS_FIELDS_AUDIT
from ..models.temporal import ORGANIZATIONATLAS_FIELDS_TEMPORAL


@admin.register(OrganizationAtlasDocument)
class OrganizationDocumentAdmin(with_history(AdminBoostModel)):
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
    search_fields = ["organization__denomination", "title", "document_type", "resume", "search_data", "source"]
    readonly_fields = [*ORGANIZATIONATLAS_FIELDS_AUDIT, "source_label", "has_event", "coverage_display", "search_data"]
    raw_id_fields = ["organization"]
    actions = ["extract_selected_documents", "extract_selected_documents_with_erase"]
    inlines = [OrganizationAtlasExtractionProposalInline]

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
        (_("Coverage"), {"fields": ("coverage_display",)}),
        (_("Search data"), {"fields": ("search_data",), "classes": ("collapse",)}),
        (
            _("Metadata"),
            {"fields": ("metadata", *ORGANIZATIONATLAS_FIELDS_AUDIT), "classes": ("collapse",)},
        ),
    )

    @admin.action(description=_("Extract"))
    def extract_selected_documents(self, request, queryset):
        from ..services.extraction import extract_documents

        count = extract_documents(queryset, force=True)
        self.message_user(request, _("Extracted %(count)s document(s).") % {"count": count})

    @admin.action(description=_("Extract with erase"))
    def extract_selected_documents_with_erase(self, request, queryset):
        from ..services.extraction import extract_documents

        count = extract_documents(queryset, force=True, erase=True)
        self.message_user(request, _("Extracted %(count)s document(s).") % {"count": count})

    @admin_boost_view(
        "confirm",
        _("Extract"),
        requires_object=True,
        permission="change",
    )
    def extract(self, request, obj, confirmed=False):
        from ..services.extraction import extract_stored_document, reset_document_extraction

        if confirmed:
            if request.POST.get("action") == "erase":
                reset_document_extraction(obj)
            extract_stored_document(obj, force=True)
            self.message_user(request, _("Document extracted."))
            return redirect(
                reverse(
                    "admin:django_organizationatlas_organizationatlasdocument_change",
                    args=[obj.pk],
                )
            )
        return {
            "confirm": _("Extract this document?"),
            "extra_confirms": [{"action": "erase", "label": _("Confirm with erase")}],
        }

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("organization").with_has_event().prefetch_related("events")

    @admin.display(description=_("Title"), ordering="title")
    def title_display(self, obj):
        return format_with_help_text(escape(obj.title), obj.document_type)

    @admin.display(description=_("Organization"), ordering="organization__denomination")
    def organization_display(self, obj):
        organization = obj.organization.denomination if obj.organization_id else ""
        return format_with_help_text(escape(organization), obj.source_label())

    @admin.display(description=_("Coverage"))
    def coverage_display(self, obj):
        coverage = {}
        if isinstance(obj.search_data, dict):
            coverage = obj.search_data.get("coverage") or {}
        if not coverage:
            return "-"
        return _(
            "%(pages)s page(s), %(blocks)s block(s), %(facts)s fact(s), "
            "%(review)s page(s) to review, %(uncertain)s non-actual event(s), "
            "%(proposals)s proposal(s), %(applied)s applied unchanged, "
            "%(corrected)s corrected, %(rejected)s rejected, "
            "%(review_ms)s ms average review time."
        ) % {
            "pages": coverage.get("pages", 0),
            "blocks": coverage.get("blocks", 0),
            "facts": coverage.get("facts", 0),
            "review": coverage.get("pages_to_review", 0),
            "uncertain": coverage.get("events_not_actual", 0),
            "proposals": coverage.get("proposals", 0),
            "applied": coverage.get("proposals_applied_unchanged", 0),
            "corrected": coverage.get("proposals_corrected", 0),
            "rejected": coverage.get("proposals_rejected", 0),
            "review_ms": coverage.get("review_ms_avg", 0),
        }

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
