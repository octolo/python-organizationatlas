from django.contrib.contenttypes.fields import GenericRelation
from django.db import models


class RichTextField(models.TextField):
    def formfield(self, **kwargs):
        from django.conf import settings
        from django.utils.module_loading import import_string

        widget_path = getattr(
            settings,
            "ORGANIZATIONATLAS_RICHTEXT_WIDGET",
            "django.forms.Textarea",
        )
        widget_class = import_string(widget_path)

        kwargs["widget"] = widget_class
        return super().formfield(**kwargs)


class OwnedRelation(GenericRelation):
    """Generic relation that only adds a lookup to the related model.

    The related model gives the owner itself: the default accessor would replace it.
    """

    def contribute_to_related_class(self, cls, related):
        pass


class ProtectedGenericRelation(OwnedRelation):
    """Generic relation that forbids deleting an object that still has related rows."""

    def bulk_related_objects(self, objs, using="default"):
        rows = super().bulk_related_objects(objs, using)
        if rows:
            raise models.ProtectedError(
                f"Cannot delete these objects because {rows.model._meta.verbose_name_plural} refer to them.",
                set(rows),
            )
        return rows
