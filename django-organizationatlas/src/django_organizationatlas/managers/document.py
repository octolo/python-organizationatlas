from django.db import models
from django.db.models import Exists, OuterRef


class OrganizationAtlasDocumentQuerySet(models.QuerySet):
    def with_has_event(self):
        """Annotate whether an event is linked to the document."""
        from ..models.event import OrganizationAtlasEvent

        return self.annotate(
            sql_has_event=Exists(
                OrganizationAtlasEvent.objects.filter(document_id=OuterRef("pk")),
            ),
        )


class OrganizationAtlasDocumentManager(models.Manager):
    def get_queryset(self):
        return OrganizationAtlasDocumentQuerySet(self.model, using=self._db)

    def with_has_event(self):
        return self.get_queryset().with_has_event()

    def has_event(self, document) -> bool:
        """Return whether an event is associated with this document."""
        if document is None or not document.pk:
            return False
        annotated = getattr(document, "sql_has_event", None)
        if annotated is not None:
            return bool(annotated)
        return self.with_has_event().filter(pk=document.pk, sql_has_event=True).exists()
