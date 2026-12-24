from django.core.management.base import BaseCommand

from django_organizationatlas.models import OrganizationAtlasEvent
from django_organizationatlas.services.extraction import extract_events


class Command(BaseCommand):
    help = "Extract names, mandates and figures from stored events"

    def add_arguments(self, parser):
        parser.add_argument("--event-id", type=int, help="Extract one event.")
        parser.add_argument("--code", help="Extract events of one organization code.")
        parser.add_argument("--force", action="store_true", help="Extract again even if the event has not changed.")
        parser.add_argument("--limit", type=int, help="Extract at most this many events.")
        parser.add_argument("--offset", type=int, default=0, help="Skip this many events before extracting.")

    def handle(self, **options):
        events = OrganizationAtlasEvent.objects.order_by("pk")
        if options["event_id"] is not None:
            events = events.filter(pk=options["event_id"])
        if options["code"]:
            events = events.filter(organization__code=options["code"])
        if options["offset"]:
            events = events[options["offset"] :]
        if options["limit"] is not None:
            events = events[: options["limit"]]
        count = extract_events(events.iterator(), force=options["force"])
        self.stdout.write(self.style.SUCCESS(f"Extracted {count} event(s)."))
