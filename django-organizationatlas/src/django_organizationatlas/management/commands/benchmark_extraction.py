"""Score the gold extraction corpus without writing business records."""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from django_organizationatlas.services.proposals import _proposal_rows
from organizationatlas.extraction.benchmark import run_benchmark


class Command(BaseCommand):
    help = "Score the gold extraction corpus. Disabled unless --run is set. Live calls also need --live and --max-cost."

    def add_arguments(self, parser):
        parser.add_argument("--run", action="store_true", help="Execute the benchmark.")
        parser.add_argument("--corpus", help="Gold corpus directory containing annotations.json.")
        parser.add_argument("--mode", action="append", dest="modes", help="nlp_only, llm_only or hybrid. Repeatable.")
        parser.add_argument("--live", action="store_true", help="Allow real aiproviders calls.")
        parser.add_argument("--provider", default="", help="Optional aiproviders provider name.")
        parser.add_argument("--max-cost", type=float, help="Required with --live.")
        parser.add_argument("--max-cases", type=int, default=50)
        parser.add_argument("--max-chars", type=int, default=20000)

    def handle(self, **options):
        if not options["run"]:
            raise CommandError("Benchmark is disabled by default. Re-run with --run.")
        corpus = Path(options["corpus"] or _default_corpus())
        if not (corpus / "annotations.json").is_file():
            raise CommandError(f"Gold corpus not found: {corpus}")
        modes = tuple(options["modes"] or (["nlp_only", "llm_only", "hybrid"] if options["live"] else ["nlp_only"]))
        document = type("GoldDocument", (), {"pk": 0})()

        def proposal_rows(result, case):
            return _proposal_rows(result, event_date="", include_events=True, document=document)

        try:
            report = run_benchmark(
                corpus,
                modes=modes,
                live=options["live"],
                max_cases=options["max_cases"],
                max_chars=options["max_chars"],
                max_cost=options["max_cost"],
                provider=options["provider"],
                proposal_rows=proposal_rows,
            )
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        except Exception as exc:
            raise CommandError(str(exc)) from exc
        forbidden = [
            f"{case['id']}:{mode}:{action}"
            for case in report.get("cases") or []
            for mode, mode_report in (case.get("modes") or {}).items()
            for action in (mode_report.get("forbidden_proposals") or [])
        ]
        report["forbidden_proposals"] = forbidden
        self.stdout.write(str(report))
        if report.get("critical_failures") or forbidden:
            raise CommandError("Critical gold cases produced a forbidden extraction or proposal.")


def _default_corpus() -> Path:
    return Path(__file__).resolve().parents[5] / "python-organizationatlas" / "tests" / "corpus" / "gold"
