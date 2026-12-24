from django.core.management.base import BaseCommand

from django_organizationatlas.models import OrganizationAtlasDocument
from django_organizationatlas.services.extraction import extract_documents


class Command(BaseCommand):
    help = "Extract names, dates, figures and events from stored documents"

    def add_arguments(self, parser):
        parser.add_argument("--document-id", type=int, help="Extract one document.")
        parser.add_argument("--code", help="Extract documents of one organization code.")
        parser.add_argument(
            "--force",
            action="store_true",
            help="Re-run analysis even if the file has not changed. Keeps the canonical representation unless the file is reread, and keeps applied or rejected proposals.",
        )
        parser.add_argument("--limit", type=int, help="Extract at most this many documents.")
        parser.add_argument("--offset", type=int, default=0, help="Skip this many documents before extracting.")

    def handle(self, **options):
        documents = OrganizationAtlasDocument.objects.exclude(file="").order_by("pk")
        if options["document_id"] is not None:
            documents = documents.filter(pk=options["document_id"])
        if options["code"]:
            documents = documents.filter(organization__code=options["code"])
        if options["offset"]:
            documents = documents[options["offset"] :]
        if options["limit"] is not None:
            documents = documents[: options["limit"]]
        count = extract_documents(documents.iterator(), force=options["force"])
        self.stdout.write(self.style.SUCCESS(f"Extracted {count} document(s)."))
