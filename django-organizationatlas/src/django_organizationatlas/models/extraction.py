"""Reviewable proposals produced from a document or event extraction."""

from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from .organization import OrganizationAtlasOrganization
from .source import OrganizationAtlasSourceBase

TARGET_MODELS = (
    "organizationatlasevent",
    "organizationatlasperson",
    "organizationatlaspersonrole",
    "organizationatlasstakeholderrelation",
)
EXTRACTED_FROM_MODELS = (
    "organizationatlasdocument",
    "organizationatlasevent",
)

PROPOSAL_ACTIONS = (
    ("add_person", _("Add person")),
    ("add_event", _("Add event")),
    ("add_officer", _("Add officer")),
    ("close_officer", _("Close officer")),
    ("update_officer", _("Update officer")),
    ("add_stakeholder", _("Add stakeholder")),
    ("keep_fact", _("Keep unclassified fact")),
)


class OrganizationAtlasExtractionProposal(OrganizationAtlasSourceBase):
    """One suggested use of an extracted fact, waiting to be applied."""

    organization = models.ForeignKey(
        OrganizationAtlasOrganization,
        on_delete=models.PROTECT,
        related_name="extraction_proposals",
        verbose_name=_("Organization"),
        help_text=_("Organization concerned by the proposal"),
    )
    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        limit_choices_to=Q(app_label="django_organizationatlas", model__in=EXTRACTED_FROM_MODELS),
        related_name="+",
        verbose_name=_("Extracted from type"),
        help_text=_("Document or event this proposal was extracted from"),
    )
    object_id = models.PositiveBigIntegerField(
        null=True,
        blank=True,
        verbose_name=_("Extracted from ID"),
        help_text=_("ID of the document or event this proposal was extracted from"),
    )
    extracted_from = GenericForeignKey("content_type", "object_id")
    action = models.CharField(
        max_length=32,
        choices=PROPOSAL_ACTIONS,
        verbose_name=_("Action"),
        help_text=_("What applying the proposal would do"),
    )
    applied = models.BooleanField(
        default=False,
        verbose_name=_("Applied"),
        help_text=_("Whether the proposal has been applied"),
    )
    title = models.CharField(
        max_length=255,
        verbose_name=_("Title"),
        help_text=_("Short description of the proposal"),
    )
    payload = models.JSONField(
        default=dict,
        blank=True,
        verbose_name=_("Payload"),
        help_text=_("Values that would be written if the proposal is applied"),
    )
    source_page = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name=_("Source page"),
        help_text=_("Page of the document where the fact was found"),
    )
    source_text = models.TextField(
        blank=True,
        default="",
        verbose_name=_("Source text"),
        help_text=_("Excerpt that supports the proposal"),
    )
    fingerprint = models.CharField(
        max_length=255,
        verbose_name=_("Fingerprint"),
        help_text=_("Stable key used to avoid proposing the same action twice"),
    )
    target_content_type = models.ForeignKey(
        ContentType,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        limit_choices_to=Q(app_label="django_organizationatlas", model__in=TARGET_MODELS),
        verbose_name=_("Target type"),
        help_text=_("Model that applying the proposal would create or update"),
    )
    target_object_id = models.PositiveBigIntegerField(
        null=True,
        blank=True,
        verbose_name=_("Target ID"),
        help_text=_("Existing record to update, empty when applying would create one"),
    )
    target = GenericForeignKey("target_content_type", "target_object_id")

    class Meta:
        verbose_name = _("Extraction proposal")
        verbose_name_plural = _("Extraction proposals")
        indexes = [
            models.Index(fields=["content_type", "object_id", "applied"]),
            models.Index(fields=["organization", "action", "applied"]),
            models.Index(fields=["target_content_type", "target_object_id"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["content_type", "object_id", "fingerprint"],
                name="unique_extraction_proposal",
            ),
        ]
        ordering = ["applied", "-created_at"]

    def clean(self):
        super().clean()
        if self.extracted_from is None:
            raise ValidationError(_("A proposal needs a document or an event."))
        if self.target_object_id and not self.target_content_type_id:
            raise ValidationError(_("A target ID needs a target type."))

    def __str__(self):
        return f"{self.get_action_display()} — {self.title}"
