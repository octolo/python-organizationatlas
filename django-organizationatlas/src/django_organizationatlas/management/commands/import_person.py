from django.core.management.base import BaseCommand, CommandError

from ...models import OrganizationAtlasPerson
from ...services.person_sources import UnknownPerson, import_person, person_providers, refresh_person, search_persons


class Command(BaseCommand):
    help = "Store persons from the sources. Without a code, search a name or refresh the persons already stored."

    def add_arguments(self, parser):
        parser.add_argument("source", nargs="?", default="", help="Source, such as wikidata.")
        parser.add_argument("codes", nargs="*", help="Codes of the persons in the source, such as Q42.")
        parser.add_argument("--search", default="", help="List the persons that the sources find by this name.")
        parser.add_argument("--refresh", action="store_true", help="Read again the persons already stored.")
        parser.add_argument("--no-follow", action="store_true", help="Do not read the other sources.")

    def handle(self, *args, source, codes, search, refresh, no_follow, **options):
        if source and source not in person_providers():
            raise CommandError(f"Unknown source. Choose one of {', '.join(sorted(person_providers()))}.")
        if search:
            self._search(search, source)
        elif refresh:
            self._refresh(source)
        elif codes:
            failed = 0
            for code in codes:
                failed += self._run(code, lambda code=code: import_person(source, code, follow=not no_follow))
            if failed:
                raise CommandError(f"{failed} of {len(codes)} persons were not stored.")
        else:
            raise CommandError("Give a source and codes, --search or --refresh.")

    def _search(self, query, source):
        errors: list[str] = []
        for row in search_persons(query, source=source, errors=errors):
            details = ", ".join(filter(None, (str(row.get(name) or "") for name in ("birth_date", "description"))))
            self.stdout.write(f"{row['backend']} {row['reference']}: {row.get('usual_name')} ({details})")
        for error in errors:
            self.stderr.write(error)

    def _refresh(self, source):
        # The first record of each person leads to the others.
        persons = OrganizationAtlasPerson.objects.filter(same_as__isnull=True)
        if source:
            persons = persons.filter(source=source)
        for person in persons.order_by("pk").iterator():
            self._run(str(person), lambda person=person: refresh_person(person))

    def _run(self, label, run) -> bool:
        try:
            result = run()
        except UnknownPerson as exc:
            self.stderr.write(str(exc))
            return True
        except Exception as exc:
            self.stderr.write(f"{label}: {exc}")
            return True
        self.stdout.write(
            f"{result.person or label}: {result.created} created, {result.updated} updated, "
            f"{result.to_complete} roles to complete."
        )
        for error in result.errors:
            self.stderr.write(error)
        return False
