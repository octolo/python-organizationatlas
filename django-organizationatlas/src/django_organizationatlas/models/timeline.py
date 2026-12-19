from django.db import models
from django.utils.translation import gettext_lazy as _

from ..managers.timeline import OrganizationAtlasTimelineManager


class OrganizationAtlasTimeline(models.Model):
    """Unsaved timeline row built from a union of organization records."""

    id = models.CharField(primary_key=True, max_length=40)
    kind = models.CharField(max_length=20)
    source_id = models.PositiveIntegerField()
    organization_id = models.PositiveIntegerField()
    start_at = models.DateField(null=True, blank=True, verbose_name=_("Date"))
    valid_from = models.DateField(null=True, blank=True)
    valid_to = models.DateField(null=True, blank=True)
    entry_type = models.CharField(max_length=100, blank=True)
    source = models.CharField(max_length=100, blank=True)
    country_code = models.CharField(max_length=2, blank=True)

    objects = OrganizationAtlasTimelineManager()

    class Meta:
        managed = False
        verbose_name = _("Timeline")
        verbose_name_plural = _("Timeline")
        default_permissions = ()

    def __str__(self):
        return self.id

    def source_label(self):
        parts = [part for part in (self.country_code, self.source) if part]
        return "/".join(parts) if parts else "-"
