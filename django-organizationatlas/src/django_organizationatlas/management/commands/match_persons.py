from django.core.management.base import BaseCommand

from ...models import OrganizationAtlasPerson, OrganizationAtlasPersonMatch
from ...services.person_matches import add_person_code, match_person


class Command(BaseCommand):
    help = "Link the records that share a register identifier, and suggest the other possible matches."

    def handle(self, *args, **options):
        created = 0
        for person in OrganizationAtlasPerson.objects.order_by("pk").iterator():
            OrganizationAtlasPersonMatch.link([person.pk])
            person.refresh_from_db()
            siren = str((person.metadata or {}).get("represented_siren") or "")
            if person.person_kind == "legal" and siren:
                # Older versions kept this identifier in the metadata only.
                add_person_code(person, "siren", siren, source=person.source, country_code=person.country_code)
            created += len(match_person(person))
        self.stdout.write(f"{created} new matches.")
