"""Views for organizationatlas app."""

import logging
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _

from .helpers import catalog_request_types, catalog_rows
from .models import OrganizationAtlasOrganization

logger = logging.getLogger(__name__)


@login_required
@permission_required(
    "django_organizationatlas.view_organizationatlasorganization",
    raise_exception=True,
)
def organization_list(request):
    """List all organizations."""
    organizations = Paginator(
        OrganizationAtlasOrganization.objects.all(),
        25,
    ).get_page(request.GET.get("page"))
    context = {
        "organizations": organizations,
    }
    return render(request, "django_organizationatlas/organization_list.html", context)


@login_required
@permission_required(
    "django_organizationatlas.view_organizationatlasorganization",
    raise_exception=True,
)
def organization_detail(request, pk):
    """Show organization details."""
    organization = get_object_or_404(OrganizationAtlasOrganization, pk=pk)
    context = {
        "organization": organization,
    }
    return render(request, "django_organizationatlas/organization_detail.html", context)


def catalog_access_required(view):
    """Keep the catalog public or require authentication, depending on settings."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if getattr(settings, "ORGANIZATIONATLAS_CATALOG_PUBLIC", False):
            return view(request, *args, **kwargs)
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not request.user.has_perm("django_organizationatlas.view_organizationatlasreference"):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapped


@catalog_access_required
def catalog_json(request):
    """Return one or more reference catalogs as JSON."""
    data_types = catalog_request_types(request)
    if not data_types:
        return JsonResponse({"error": "At least one type is required."}, status=400)
    country = request.GET.get("country") or None
    return JsonResponse(catalog_rows(*data_types, country=country), safe=False)


@permission_required(
    "django_organizationatlas.change_organizationatlasorganization",
    raise_exception=True,
)
def organization_enrich(request, pk):
    """Trigger organization enrichment."""
    organization = get_object_or_404(OrganizationAtlasOrganization, pk=pk)

    if request.method == "POST":
        try:
            enriched = organization.enrich()
        except Exception:
            logger.exception(
                "Organization enrichment failed",
                extra={"organization_id": organization.pk},
            )
            enriched = False
        if enriched:
            messages.success(
                request, _("Successfully enriched %(organization)s") % {"organization": organization.denomination}
            )
        else:
            messages.error(
                request, _("Failed to enrich %(organization)s") % {"organization": organization.denomination}
            )
        return redirect("django_organizationatlas:organization-detail", pk=pk)

    return render(request, "django_organizationatlas/organization_enrich.html", {"organization": organization})
