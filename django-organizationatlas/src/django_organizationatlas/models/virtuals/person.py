"""Persons found in the sources, before they are stored."""

from typing import ClassVar

from django.db import models
from django.utils.translation import gettext_lazy as _
from virtualqueryset.models import VirtualModel
from virtualqueryset.queryset import VirtualQuerySet


class OrganizationAtlasVirtualPersonManager(models.Manager):
    def get_queryset(self):
        return self.from_rows([])

    def from_rows(self, rows):
        """Return the rows of a search as records."""
        names = {field.name for field in self.model._meta.fields}
        found = []
        for row in rows:
            values = {name: row.get(name) or "" for name in names - {"id"}}
            found.append(self.model(id=f"{row['backend']}:{row['reference']}", **values))
        return VirtualQuerySet(model=self.model, data=found)


class OrganizationAtlasVirtualPerson(VirtualModel):
    id = models.CharField(max_length=500, primary_key=True)
    usual_name = models.CharField(max_length=300, verbose_name=_("Usual name"))
    description = models.CharField(max_length=1000, verbose_name=_("Description"))
    birth_date = models.CharField(max_length=20, verbose_name=_("Birth date"))
    birth_date_precision = models.CharField(max_length=20, verbose_name=_("Birth date precision"))
    birth_place = models.CharField(max_length=255, verbose_name=_("Birth place"))
    death_date = models.CharField(max_length=20, verbose_name=_("Death date"))
    reference = models.CharField(max_length=255, verbose_name=_("Code"))
    url = models.CharField(max_length=500, verbose_name=_("URL"))
    backend = models.CharField(max_length=100, verbose_name=_("Source"))
    backend_name = models.CharField(max_length=200, verbose_name=_("Source"))

    objects: ClassVar[models.Manager["OrganizationAtlasVirtualPerson"]] = OrganizationAtlasVirtualPersonManager()

    class Meta:
        managed = False
        verbose_name = _("Person of the sources")
        verbose_name_plural = _("Persons of the sources")

    def __str__(self):
        return self.usual_name or self.reference
