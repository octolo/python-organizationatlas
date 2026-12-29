from django.core.management.base import BaseCommand

from ...models import OrganizationAtlasOrganization, OrganizationAtlasOrganizationMatch
from ...services.organization_matches import match_organization


class Command(BaseCommand):
    help = "Link the organizations that share a register identifier."

    def handle(self, *args, **options):
        created = 0
        for organization in OrganizationAtlasOrganization.objects.order_by("pk").iterator():
            OrganizationAtlasOrganizationMatch.link([organization.pk])
            organization.refresh_from_db()
            created += len(match_organization(organization))
        self.stdout.write(f"{created} new matches.")
