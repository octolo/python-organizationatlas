from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from .source import OrganizationAtlasSourceBase


class OrganizationAtlasGrouping(OrganizationAtlasSourceBase):
    """Named party that is neither a natural person nor a legal entity.

    An indivision is one kind. Further kinds are references in the Grouping category.
    """

    name = models.CharField(
        max_length=255,
        verbose_name=_("Name"),
        help_text=_("Name of the grouping, for example Indivision Durand"),
    )
    kind = models.ForeignKey(
        "django_organizationatlas.OrganizationAtlasReference",
        on_delete=models.PROTECT,
        related_name="groupings",
        limit_choices_to={"category__name": "Grouping"},
        verbose_name=_("Kind"),
        help_text=_("Kind of grouping, for example an indivision"),
    )

    class Meta:
        verbose_name = _("Grouping")
        verbose_name_plural = _("Groupings")
        ordering = ["name"]

    def clean(self):
        super().clean()
        if self.kind_id and self.kind.category.name != "Grouping":
            raise ValidationError({"kind": _("Reference must belong to the 'Grouping' category.")})

    def __str__(self):
        return self.name
