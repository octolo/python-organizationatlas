from django.core.management.base import BaseCommand

from ...models import OrganizationAtlasPerson
from ...models.person_match import link_persons
from ...services.person_matches import match_person


class Command(BaseCommand):
    help = "Link the records that share a register identifier, and suggest the other possible matches."

    def handle(self, *args, **options):
        created = 0
        for person in OrganizationAtlasPerson.objects.order_by("pk").iterator():
            link_persons([person.pk])
            person.refresh_from_db()
            created += len(match_person(person))
        self.stdout.write(f"{created} new matches.")
