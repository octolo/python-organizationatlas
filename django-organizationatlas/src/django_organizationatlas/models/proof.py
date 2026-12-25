"""Immutable extraction representations used as write-time proof."""

from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from .extraction import EXTRACTED_FROM_MODELS
from .organization import OrganizationAtlasOrganization
from .source import OrganizationAtlasSourceBase


class OrganizationAtlasExtractionRepresentation(OrganizationAtlasSourceBase):
    """One canonical representation kept independently of live search_data."""

    organization = models.ForeignKey(
        OrganizationAtlasOrganization,
        on_delete=models.PROTECT,
        related_name="extraction_representations",
        verbose_name=_("Organization"),
        help_text=_("Organization this representation belongs to"),
    )
    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.PROTECT,
        limit_choices_to=Q(app_label="django_organizationatlas", model__in=EXTRACTED_FROM_MODELS),
        related_name="+",
        verbose_name=_("Extracted from type"),
        help_text=_("Document or event this representation was built from"),
    )
    object_id = models.PositiveBigIntegerField(
        verbose_name=_("Extracted from ID"),
        help_text=_("ID of the document or event this representation was built from"),
    )
    extracted_from = GenericForeignKey("content_type", "object_id")
    representation_id = models.CharField(
        max_length=64,
        verbose_name=_("Representation ID"),
        help_text=_("Stable identifier of the canonical representation"),
    )
    run_id = models.CharField(
        max_length=64,
        blank=True,
        default="",
        verbose_name=_("Run ID"),
        help_text=_("Extraction run that produced this representation"),
    )
    file_hash = models.CharField(
        max_length=64,
        blank=True,
        default="",
        verbose_name=_("File hash"),
        help_text=_("Hash of the source file or event text"),
    )
    engine_version = models.CharField(
        max_length=32,
        blank=True,
        default="",
        verbose_name=_("Engine version"),
        help_text=_("Extraction engine version that stored this representation"),
    )
    representation = models.JSONField(
        default=dict,
        verbose_name=_("Representation"),
        help_text=_("Canonical pages stored once for this representation"),
    )
    evidence = models.JSONField(
        default=list,
        blank=True,
        verbose_name=_("Evidence"),
        help_text=_("Located spans that refer to this representation"),
    )

    class Meta:
        verbose_name = _("Extraction representation")
        verbose_name_plural = _("Extraction representations")
        indexes = [
            models.Index(fields=["content_type", "object_id", "representation_id"]),
            models.Index(fields=["organization", "file_hash"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["content_type", "object_id", "representation_id"],
                name="unique_extraction_representation",
            ),
        ]
        ordering = ["-created_at"]

    def clean(self):
        super().clean()
        if self.extracted_from is None:
            raise ValidationError(_("A representation needs a document or an event."))
        if not str(self.representation_id or "").strip():
            raise ValidationError(_("A representation needs an identifier."))

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError(_("Saved extraction representations cannot be changed."))
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.representation_id} — {self.extracted_from}"
