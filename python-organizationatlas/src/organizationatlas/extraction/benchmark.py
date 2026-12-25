"""Reproducible extraction benchmark against the gold corpus."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .ai import enhance_extraction, prompt_fingerprint
from .engine import ENGINE_VERSION, extract_document, extract_text
from .evaluate import score_gold

_DEFAULT_MAX_CASES = 50
_DEFAULT_MAX_CHARS = 20000


def load_gold_cases(corpus_dir: Path) -> list[dict[str, Any]]:
    payload = json.loads((corpus_dir / "annotations.json").read_text(encoding="utf-8"))
    return list(payload.get("cases") or [])


def run_benchmark(
    corpus_dir: Path,
    *,
    modes: tuple[str, ...] = ("nlp_only",),
    live: bool = False,
    fixture: dict[str, Any] | None = None,
    max_cases: int = _DEFAULT_MAX_CASES,
    max_chars: int = _DEFAULT_MAX_CHARS,
    max_cost: float | None = None,
    max_tokens: int | None = None,
    provider: str = "",
    proposal_rows: Any = None,
) -> dict[str, Any]:
    """Score gold cases. Live provider calls stay off unless ``live`` is true."""
    if live and max_cost is None:
        raise ValueError("Live benchmark requires an explicit cost budget.")
    if live:
        _ensure_live_provider(provider)
    cases = load_gold_cases(corpus_dir)[: max(max_cases, 0)]
    report: dict[str, Any] = {
        "engine_version": ENGINE_VERSION,
        "prompt_hash": prompt_fingerprint(),
        "live": live,
        "provider": provider,
        "modes": list(modes),
        "cases": [],
        "unknown_usage": False,
        "unknown_tokens": False,
        "max_tokens": max_tokens,
    }
    spent = 0.0
    tokens_spent = 0
    for case in cases:
        text, result_mode_pages = _load_case(corpus_dir, case)
        if len(text) > max_chars:
            report["cases"].append({"id": case["id"], "status": "skipped", "reason": "max_chars"})
            continue
        case_report = {"id": case["id"], "critical": bool(case.get("critical")), "modes": {}}
        for mode in modes:
            if live and mode != "nlp_only" and max_cost is not None and spent >= max_cost:
                raise ValueError("Live benchmark exceeded the cost budget.")
            if live and mode != "nlp_only" and max_tokens is not None and tokens_spent >= max_tokens:
                raise ValueError("Live benchmark exceeded the token budget.")
            result = _extract_case(
                corpus_dir,
                case,
                text,
                result_mode_pages,
                mode=mode,
                live=live,
                fixture=fixture,
                provider=provider,
            )
            if result.get("status") == "skipped":
                case_report["modes"][mode] = result
                continue
            scored = score_gold(result, case.get("gold") or {}, text)
            usage = ((result.get("metrics") or {}).get("total_cost")) or ((result.get("ai") or {}).get("usage") or {}).get("total_cost")
            tokens = ((result.get("metrics") or {}).get("total_tokens")) or ((result.get("ai") or {}).get("usage") or {}).get("total_tokens")
            if live and mode != "nlp_only":
                if usage in {None, ""}:
                    report["unknown_usage"] = True
                else:
                    spent += float(usage)
                    if max_cost is not None and spent > max_cost:
                        raise ValueError("Live benchmark exceeded the cost budget.")
                if tokens in {None, ""}:
                    report["unknown_tokens"] = True
                else:
                    tokens_spent += int(tokens)
                    if max_tokens is not None and tokens_spent > max_tokens:
                        raise ValueError("Live benchmark exceeded the token budget.")
            mode_report = {
                "status": "scored",
                "score": scored,
                "ai_status": (result.get("ai") or {}).get("status") or "",
                "fallback": (result.get("metrics") or {}).get("fallback") or "",
                "model": (result.get("ai") or {}).get("model") or "",
                "provider": (result.get("ai") or {}).get("provider") or "",
            }
            if proposal_rows is not None:
                rows = proposal_rows(result, case)
                mode_report["proposal_actions"] = [row.get("action") for row in rows]
                mode_report["forbidden_proposals"] = _forbidden_proposals(case, rows)
            case_report["modes"][mode] = mode_report
        report["cases"].append(case_report)
    report["spent"] = spent
    report["tokens_spent"] = tokens_spent
    scored_modes = [
        mode_report
        for case in report["cases"]
        for mode_report in (case.get("modes") or {}).values()
        if isinstance(mode_report, dict) and mode_report.get("status") == "scored"
    ]
    report["empty_extractions"] = sum(
        1 for item in scored_modes if (item.get("score") or {}).get("empty_extraction")
    )
    report["fallbacks"] = sum(1 for item in scored_modes if item.get("fallback"))
    report["evidence_ambiguous"] = sum(
        int((item.get("score") or {}).get("evidence_ambiguous") or 0) for item in scored_modes
    )
    report["evidence_unlocated"] = sum(
        int((item.get("score") or {}).get("evidence_unlocated") or 0) for item in scored_modes
    )
    report["skipped_live"] = sum(
        1
        for case in report["cases"]
        for mode_report in (case.get("modes") or {}).values()
        if isinstance(mode_report, dict) and mode_report.get("reason") == "live_disabled"
    )
    report["critical_failures"] = [
        case["id"]
        for case in report["cases"]
        for mode_report in (case.get("modes") or {}).values()
        if case.get("critical") and isinstance(mode_report, dict) and not (mode_report.get("score") or {}).get("critical_ok", True)
    ]
    return report


def _load_case(corpus_dir: Path, case: dict[str, Any]) -> tuple[str, list[str] | None]:
    path = corpus_dir / case["text_file"]
    if path.suffix.casefold() == ".pdf":
        result = extract_document(path.read_bytes(), path.name, mode="nlp_only")
        pages = [str(page.get("text") or "") for page in (result.get("representation") or {}).get("pages") or []]
        return "\n".join(pages), pages
    text = path.read_text(encoding="utf-8")
    return text, None


def _extract_case(
    corpus_dir: Path,
    case: dict[str, Any],
    text: str,
    pages: list[str] | None,
    *,
    mode: str,
    live: bool,
    fixture: dict[str, Any] | None,
    provider: str = "",
) -> dict[str, Any]:
    path = corpus_dir / case["text_file"]
    if path.suffix.casefold() == ".pdf":
        result = extract_document(path.read_bytes(), path.name, mode="nlp_only" if mode == "nlp_only" else mode)
    else:
        result = extract_text(text, mode="nlp_only" if mode == "nlp_only" else mode)
    if mode == "nlp_only":
        return result
    payload = (fixture or {}).get(case["id"])
    if payload:
        return _enhance_with_fixture(result, pages or [text], payload, mode=mode)
    if not live:
        return {"status": "skipped", "reason": "live_disabled"}
    return enhance_extraction(result, pages or [text], enabled=True, mode=mode, provider=provider)


def _ensure_live_provider(provider: str) -> None:
    from .ai import _ready_providers

    _ready_providers(provider)


def _forbidden_proposals(case: dict[str, Any], rows: list[dict[str, Any]]) -> list[str]:
    found = []
    actions = {row.get("action") for row in rows}
    for action in (case.get("gold") or {}).get("forbidden_actions") or []:
        if action.startswith("add_event:"):
            event = action.split(":", 1)[1]
            if any(row.get("action") == "add_event" and event in str(row.get("title") or "") for row in rows):
                found.append(action)
        elif action in actions:
            found.append(action)
    return found


def _enhance_with_fixture(result: dict[str, Any], pages: list[str], payload: dict[str, Any], *, mode: str) -> dict[str, Any]:
    from . import ai as extraction_ai

    extracted = payload.get("extracted") if isinstance(payload.get("extracted"), dict) else payload

    def fake_run(intent, instruction, pages, **kwargs):
        return ({"extracted": extracted}, "fixture", False, False)

    original = extraction_ai._run_intent
    extraction_ai._run_intent = fake_run
    try:
        return enhance_extraction(result, pages, enabled=True, mode=mode)
    finally:
        extraction_ai._run_intent = original


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score the extraction gold corpus. Disabled unless --run is set.")
    parser.add_argument("--run", action="store_true", help="Execute the benchmark.")
    parser.add_argument("--corpus", type=Path, help="Gold corpus directory containing annotations.json.")
    parser.add_argument("--mode", action="append", dest="modes", help="nlp_only, llm_only or hybrid. Repeatable.")
    parser.add_argument("--live", action="store_true", help="Allow real aiproviders calls.")
    parser.add_argument("--provider", default="", help="Optional aiproviders provider name.")
    parser.add_argument("--fixture", type=Path, help="JSON fixture of simulated LLM payloads by case id.")
    parser.add_argument("--max-cases", type=int, default=_DEFAULT_MAX_CASES)
    parser.add_argument("--max-chars", type=int, default=_DEFAULT_MAX_CHARS)
    parser.add_argument("--max-cost", type=float, help="Required with --live.")
    parser.add_argument("--max-tokens", type=int, help="Optional live token budget, checked before each request.")
    parser.add_argument("--output", type=Path, help="Write the JSON report to this file.")
    args = parser.parse_args(argv)
    if not args.run:
        print("Benchmark is disabled by default. Re-run with --run. Live calls also need --live and --max-cost.")
        return 2
    if args.corpus is None:
        print("A --corpus directory is required.")
        return 2
    fixture = json.loads(args.fixture.read_text(encoding="utf-8")) if args.fixture else None
    try:
        modes = tuple(args.modes or (["nlp_only", "llm_only", "hybrid"] if args.live else ["nlp_only"]))
        report = run_benchmark(
            args.corpus,
            modes=modes,
            live=args.live,
            fixture=fixture,
            max_cases=args.max_cases,
            max_chars=args.max_chars,
            max_cost=args.max_cost,
            max_tokens=args.max_tokens,
            provider=args.provider,
        )
    except Exception as exc:
        print(str(exc))
        return 2
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(payload + "\n", encoding="utf-8")
    else:
        print(payload)
    return 1 if report.get("critical_failures") else 0


if __name__ == "__main__":
    sys.exit(main())
