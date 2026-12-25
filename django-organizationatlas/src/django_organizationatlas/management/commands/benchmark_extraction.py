"""Score the gold extraction corpus without writing business records."""

import json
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
        parser.add_argument("--fixture", help="JSON fixture of simulated LLM payloads by case id.")
        parser.add_argument("--semantic-fixture", help="JSON fixture of simulated verifier verdicts.")
        parser.add_argument("--matrix", action="append", dest="matrix", help="A, B, C, D or E. Repeatable.")
        parser.add_argument("--max-cost", type=float, help="Required with --live.")
        parser.add_argument("--max-tokens", type=int, help="Optional live token budget.")
        parser.add_argument("--max-cases", type=int, default=50)
        parser.add_argument("--max-chars", type=int, default=20000)
        parser.add_argument("--output", help="Write the JSON report to this file.")

    def handle(self, **options):
        _require_benchmark_run(options)
        corpus = _benchmark_corpus(options)
        report = _run_benchmark_report(corpus, options)
        forbidden = _collect_forbidden_proposals(report)
        report["forbidden_proposals"] = forbidden
        _write_benchmark_report(self, report, options)
        if report.get("critical_failures") or forbidden:
            raise CommandError("Critical gold cases produced a forbidden extraction or proposal.")


def _require_benchmark_run(options: dict) -> None:
    if not options["run"]:
        raise CommandError("Benchmark is disabled by default. Re-run with --run.")


def _benchmark_corpus(options: dict) -> Path:
    corpus = Path(options["corpus"] or _default_corpus())
    if not (corpus / "annotations.json").is_file():
        raise CommandError(f"Gold corpus not found: {corpus}")
    return corpus


def _load_json_fixture(path: str | None):
    if not path:
        return None
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _benchmark_modes(options: dict) -> tuple:
    return tuple(options["modes"] or (["nlp_only", "llm_only", "hybrid"] if options["live"] else ["nlp_only"]))


def _gold_proposal_rows_for(document):
    def proposal_rows(result, case):
        return _proposal_rows(result, event_date="", include_events=True, document=document)

    return proposal_rows


def _run_benchmark_report(corpus: Path, options: dict) -> dict:
    document = type("GoldDocument", (), {"pk": 0})()
    try:
        return run_benchmark(
            corpus,
            modes=_benchmark_modes(options),
            live=options["live"],
            fixture=_load_json_fixture(options.get("fixture")),
            max_cases=options["max_cases"],
            max_chars=options["max_chars"],
            max_cost=options["max_cost"],
            max_tokens=options["max_tokens"],
            provider=options["provider"],
            proposal_rows=_gold_proposal_rows_for(document),
            matrix=tuple(options["matrix"] or ()),
            semantic_fixture=_load_json_fixture(options.get("semantic_fixture")),
        )
    except ValueError as exc:
        raise CommandError(str(exc)) from exc
    except Exception as exc:
        raise CommandError(str(exc)) from exc


def _forbidden_from_cases(cases, prefix: str = "") -> list[str]:
    return [
        f"{prefix}{case['id']}:{mode}:{action}"
        for case in cases or []
        for mode, mode_report in (case.get("modes") or {}).items()
        for action in (mode_report.get("forbidden_proposals") or [])
    ]


def _collect_forbidden_proposals(report: dict) -> list[str]:
    forbidden = _forbidden_from_cases(report.get("cases") or [])
    if report.get("matrix"):
        for key, matrix_report in report["matrix"].items():
            forbidden.extend(_forbidden_from_cases(matrix_report.get("cases") or [], prefix=f"{key}:"))
    return forbidden


def _write_benchmark_report(command, report: dict, options: dict) -> None:
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if options.get("output"):
        Path(options["output"]).write_text(payload + "\n", encoding="utf-8")
        return
    command.stdout.write(payload)


def _default_corpus() -> Path:
    return Path(__file__).resolve().parents[5] / "python-organizationatlas" / "tests" / "corpus" / "gold"
