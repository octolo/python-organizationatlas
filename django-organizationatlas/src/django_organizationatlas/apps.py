"""Django app configuration."""

from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _
from django.core.exceptions import ImproperlyConfigured
from django.db.models.signals import post_delete, post_migrate, post_save, pre_delete


class DjangoOrganizationatlasConfig(AppConfig):
    """Configuration for the django_organizationatlas app."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "django_organizationatlas"
    verbose_name = _("Organization Atlas")

    def ready(self):
        self.register_simple_history()
        from .models import OrganizationAtlasOrganizationMatch, OrganizationAtlasPersonMatch
        from .models.match import relink_after_delete

        for match_model in (OrganizationAtlasOrganizationMatch, OrganizationAtlasPersonMatch):
            post_delete.connect(relink_after_delete, sender=match_model)
        post_migrate.connect(_load_default_references, sender=self)

    def register_simple_history(self):
        """Track every concrete model."""
        try:
            from simple_history import register
        except ImportError as exc:
            raise ImproperlyConfigured("django-simple-history is required. Install django-organizationatlas.") from exc
        if not self.apps.is_installed("simple_history"):
            raise ImproperlyConfigured("Add 'simple_history' to INSTALLED_APPS.")
        # A proxy comes after its concrete model.
        for model in sorted(self.get_models(), key=lambda model: model._meta.proxy):
            if model._meta.proxy:
                _relay_signals(model)
                continue
            if not model._meta.managed:
                continue
            if getattr(model._meta, "simple_history_manager_attribute", None):
                continue
            register(
                model,
                app=self.name,
                table_name=f"oa_hist_{model._meta.model_name}",
            )


def _relay_signals(proxy):
    """Let what listens to a model, such as its history, see the changes made through a proxy."""
    concrete = proxy._meta.concrete_model
    proxy._meta.simple_history_manager_attribute = concrete._meta.simple_history_manager_attribute

    def relay(sender, signal, **kwargs):
        signal.send(sender=concrete, **kwargs)

    for signal in (post_save, pre_delete, post_delete):
        signal.connect(relay, sender=proxy, weak=False)


def _load_default_references(sender, **kwargs):
    from django.db.utils import OperationalError, ProgrammingError

    from .services.reference import load_default_references

    if getattr(sender, "name", "") != "django_organizationatlas":
        return
    try:
        load_default_references()
    except (OperationalError, ProgrammingError):
        return
