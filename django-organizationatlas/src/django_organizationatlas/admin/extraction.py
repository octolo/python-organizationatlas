from django.contrib import admin, messages
from django.contrib.contenttypes.admin import GenericTabularInline
from django.shortcuts import redirect
from django.urls import NoReverseMatch, reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from django_boosted import AdminBoostModel, admin_boost_view

from .history import with_history
from ..models.extraction import OrganizationAtlasExtractionProposal
from ..models.source import ORGANIZATIONATLAS_FIELDS_AUDIT, ORGANIZATIONATLAS_FIELDS_SOURCE


class OrganizationAtlasExtractionProposalInline(GenericTabularInline):
    model = OrganizationAtlasExtractionProposal
    ct_field = "content_type"
    ct_fk_field = "object_id"
    extra = 0
    show_change_link = True
    can_delete = False
    fields = ["action", "target_display", "title", "applied", "source_page", "original_display", "source_text"]
    readonly_fields = [
        "action",
        "target_display",
        "title",
        "applied",
        "source_page",
        "original_display",
        "source_text",
    ]

    @admin.display(description=_("Original"))
    def original_display(self, obj):
        return _original_display(obj)

    @admin.display(description=_("Target"))
    def target_display(self, obj):
        return _target_display(obj)

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(OrganizationAtlasExtractionProposal)
class OrganizationAtlasExtractionProposalAdmin(with_history(AdminBoostModel)):
    list_display = [
        "title",
        "action",
        "target_display",
        "review_display",
        "applied",
        "organization",
        "extracted_from_display",
        "created_at",
    ]
    list_filter = ["applied", "action", "target_content_type", "content_type", "source", "created_at"]
    search_fields = ["title", "source_text", "organization__denomination"]
    readonly_fields = [
        "organization",
        "extracted_from_display",
        "action",
        "applied",
        "title",
        "review_display",
        "destination_display",
        "diff_display",
        "dependency_display",
        "source_page",
        "original_display",
        "source_text",
        "fingerprint",
        "target_content_type",
        "target_object_id",
        "target_display",
        *ORGANIZATIONATLAS_FIELDS_AUDIT,
        "source_label",
    ]
    actions = ["apply_selected_proposals", "reject_selected_proposals"]
    raw_id_fields = ["organization"]

    @admin_boost_view(
        "confirm",
        _("Apply"),
        requires_object=True,
        permission="change",
    )
    def apply(self, request, obj, confirmed=False):
        from ..services.proposals import accept_proposal

        if confirmed:
            from ..services.proposals import ProposalReviewError

            try:
                accept_proposal(obj, force=True)
            except ProposalReviewError as exc:
                self.message_user(request, str(exc), level=messages.ERROR)
            else:
                self.message_user(request, _("Proposal applied."))
            return redirect(
                reverse(
                    "admin:django_organizationatlas_organizationatlasextractionproposal_change",
                    args=[obj.pk],
                )
            )
        if obj.applied:
            return {"confirm": _("Reapply this proposal?")}
        return {"confirm": _("Apply this proposal?")}

    @admin_boost_view(
        "form",
        _("Reject"),
        requires_object=True,
        permission="change",
    )
    def reject(self, request, obj):
        from ..forms.extraction import RejectProposalForm
        from ..services.proposals import ProposalReviewError, reject_proposal

        change_url = reverse(
            "admin:django_organizationatlas_organizationatlasextractionproposal_change",
            args=[obj.pk],
        )
        if request.method == "POST":
            form = RejectProposalForm(request.POST)
            if form.is_valid():
                try:
                    reject_proposal(obj, reason=form.cleaned_data.get("reason") or "")
                except ProposalReviewError as exc:
                    self.message_user(request, str(exc), level=messages.ERROR)
                else:
                    self.message_user(request, _("Proposal rejected."))
                return redirect(change_url)
        else:
            form = RejectProposalForm()
        return {"form": form}

    @admin_boost_view(
        "form",
        _("Choose person"),
        requires_object=True,
        permission="change",
    )
    def choose_person(self, request, obj):
        from ..forms.extraction import choose_person_form
        from ..services.proposals import ProposalReviewError, choose_person

        change_url = reverse(
            "admin:django_organizationatlas_organizationatlasextractionproposal_change",
            args=[obj.pk],
        )
        candidates = (obj.payload or {}).get("candidates") or []
        form_class = choose_person_form(candidates)
        if request.method == "POST":
            form = form_class(request.POST)
            if form.is_valid():
                try:
                    choose_person(obj, int(form.cleaned_data["person_id"]))
                except (ProposalReviewError, ValueError) as exc:
                    self.message_user(request, str(exc), level=messages.ERROR)
                else:
                    self.message_user(request, _("Person chosen."))
                return redirect(change_url)
        else:
            form = form_class()
        return {"form": form}

    @admin_boost_view(
        "form",
        _("Change destination"),
        requires_object=True,
        permission="change",
    )
    def change_destination(self, request, obj):
        from ..forms.extraction import destination_form
        from ..services.proposals import ProposalReviewError, change_destination

        change_url = reverse(
            "admin:django_organizationatlas_organizationatlasextractionproposal_change",
            args=[obj.pk],
        )
        form_class = destination_form(obj.action)
        if request.method == "POST":
            form = form_class(request.POST)
            if form.is_valid():
                try:
                    change_destination(obj, form.cleaned_data["destination"])
                except ProposalReviewError as exc:
                    self.message_user(request, str(exc), level=messages.ERROR)
                else:
                    self.message_user(request, _("Destination updated."))
                return redirect(change_url)
        else:
            form = form_class(initial={"destination": obj.action})
        return {"form": form}

    def has_add_permission(self, request):
        return False

    def lookup_allowed(self, lookup, value, request=None):
        if lookup in {
            "content_type__model",
            "object_id",
            "target_content_type__model",
            "target_object_id",
        }:
            return True
        return super().lookup_allowed(lookup, value, request)

    def change_fieldsets(self):
        self.add_to_fieldset(
            None,
            (
                "organization",
                "extracted_from_display",
                "action",
                "applied",
                "title",
                "target_display",
                "review_display",
                "destination_display",
                "diff_display",
                "dependency_display",
                "source_page",
                "original_display",
                "source_text",
                "payload",
            ),
        )
        self.add_to_fieldset(_("source"), ORGANIZATIONATLAS_FIELDS_SOURCE)

    @admin.action(description=_("Apply selected proposals"))
    def apply_selected_proposals(self, request, queryset):
        from ..services.proposals import ProposalReviewError, accept_proposals

        applied = 0
        blocked = 0
        try:
            applied = len(accept_proposals(queryset))
        except ProposalReviewError:
            for proposal in queryset:
                try:
                    from ..services.proposals import accept_proposal

                    accept_proposal(proposal, force=True)
                except ProposalReviewError:
                    blocked += 1
                else:
                    applied += 1
        self.message_user(request, _("Applied %(count)s proposal(s).") % {"count": applied})
        if blocked:
            self.message_user(
                request,
                _("Skipped %(count)s proposal(s) that still need review.") % {"count": blocked},
                level=messages.WARNING,
            )

    @admin.action(description=_("Reject selected proposals"))
    def reject_selected_proposals(self, request, queryset):
        from ..services.proposals import ProposalReviewError, reject_proposal

        rejected = 0
        for proposal in queryset:
            try:
                reject_proposal(proposal)
            except ProposalReviewError:
                continue
            rejected += 1
        self.message_user(request, _("Rejected %(count)s proposal(s).") % {"count": rejected})

    @admin.display(description=_("Review"))
    def review_display(self, obj):
        payload = obj.payload or {}
        if payload.get("review_status") == "rejected":
            reason = payload.get("reject_reason")
            return _("Rejected: %(reason)s") % {"reason": reason} if reason else _("Rejected")
        if payload.get("review_status") == "blocked":
            return _("Blocked")
        if payload.get("review_status") == "conflict":
            return _("Conflict")
        if payload.get("identity") == "ambiguous" and not payload.get("chosen_person_id"):
            return _("Ambiguous identity")
        if payload.get("identity") == "matched":
            return _("Matched")
        return _("Pending")

    @admin.display(description=_("Destination"))
    def destination_display(self, obj):
        payload = obj.payload or {}
        return payload.get("destination") or obj.get_action_display()

    @admin.display(description=_("Diff"))
    def diff_display(self, obj):
        target = getattr(obj, "target", None)
        payload = obj.payload or {}
        if payload.get("conflict"):
            conflict = payload["conflict"]
            return _("Current %(current)s / proposed %(proposed)s") % conflict
        if target is None:
            return _("Create")
        return _("Match existing record")

    @admin.display(description=_("Dependencies"))
    def dependency_display(self, obj):
        depends_on = (obj.payload or {}).get("depends_on") or []
        return ", ".join(depends_on) if depends_on else "-"

    @admin.display(description=_("Target"))
    def target_display(self, obj):
        return _target_display(obj)

    @admin.display(description=_("Extracted from"))
    def extracted_from_display(self, obj):
        return _extracted_from_link(obj)

    @admin.display(description=_("Original"))
    def original_display(self, obj):
        return _original_display(obj)


def _target_display(obj):
    model = None
    if obj.target_content_type_id:
        model = obj.target_content_type.model_class()
    label = str(model._meta.verbose_name) if model is not None else "-"
    target = getattr(obj, "target", None)
    if target is None:
        return label
    return format_html("{} — {}", label, _admin_link(target))


def _extracted_from_link(obj):
    source = getattr(obj, "extracted_from", None)
    if source is None:
        return "-"
    return _admin_link(source)


def _admin_link(obj):
    try:
        url = reverse(
            f"admin:django_organizationatlas_{obj._meta.model_name}_change",
            args=[obj.pk],
        )
    except NoReverseMatch:
        return str(obj)
    return format_html('<a href="{}">{}</a>', url, obj)


def _original_display(obj):
    document = _proposal_document(obj)
    if document is None or not document.file:
        return "-"
    try:
        url = document.file.url
    except ValueError:
        return "-"
    page = obj.source_page
    filename = str(document.file.name or "").lower()
    if page and filename.endswith(".pdf"):
        url = f"{url}#page={int(page)}"
    if page:
        label = _("Open original, page %(page)s") % {"page": page}
    else:
        label = _("Open original")
    return format_html(
        '<a href="{}" target="_blank" rel="noopener noreferrer">{}</a>',
        url,
        label,
    )


def _proposal_document(obj):
    from ..models.document import OrganizationAtlasDocument
    from ..models.event import OrganizationAtlasEvent

    source = getattr(obj, "extracted_from", None)
    if isinstance(source, OrganizationAtlasDocument):
        return source
    if isinstance(source, OrganizationAtlasEvent):
        return source.document
    return None
