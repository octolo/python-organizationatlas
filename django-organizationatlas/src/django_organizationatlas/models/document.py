from django.contrib.contenttypes.fields import GenericRelation
from django.db import models
from django.utils.translation import gettext_lazy as _

from ..managers.document import OrganizationAtlasDocumentManager
from ..storage import data_file_storage, document_file_upload_to
from .organization import OrganizationAtlasOrganization
from .source import OrganizationAtlasSourceBase
from .temporal import TemporalValidityMixin


class OrganizationAtlasDocument(TemporalValidityMixin, OrganizationAtlasSourceBase):
    """Organization documents from various backends."""

    organization = models.ForeignKey(
        OrganizationAtlasOrganization,
        on_delete=models.PROTECT,
        related_name="documents",
        verbose_name=_("Organization"),
        help_text=_("Organization this document belongs to"),
    )
    document_type = models.CharField(
        max_length=100,
        verbose_name=_("Document Type"),
        help_text=_("Type of document (e.g., bodacc, kbis, balo)"),
    )
    title = models.CharField(
        max_length=255,
        verbose_name=_("Title"),
        help_text=_("Document title"),
    )
    date = models.DateField(
        null=True,
        blank=True,
        verbose_name=_("Date"),
        help_text=_("Document date"),
    )
    file = models.FileField(
        upload_to=document_file_upload_to,
        storage=data_file_storage,
        blank=True,
        verbose_name=_("File"),
        help_text=_("Stored document file"),
    )
    resume = models.TextField(
        blank=True,
        verbose_name=_("Resume"),
        help_text=_("Short resume of the document"),
    )
    search_data = models.JSONField(
        default=dict,
        blank=True,
        verbose_name=_("Search data"),
        help_text=_("Names, dates, figures and events kept for search"),
    )
    extraction_proposals = GenericRelation(
        "django_organizationatlas.OrganizationAtlasExtractionProposal",
        related_query_name="document",
    )

    class Meta:
        verbose_name = _("Document")
        verbose_name_plural = _("Documents")
        indexes = [
            models.Index(fields=["organization", "country_code"]),
            models.Index(fields=["document_type"]),
            models.Index(fields=["date"]),
        ]

    objects = OrganizationAtlasDocumentManager()

    def __str__(self):
        return f"{self.organization.denomination} - {self.source} - {self.document_type}"
