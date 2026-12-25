"""Reproducible extraction benchmark against the gold corpus."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, NotRequired, TypedDict

from .ai import enhance_extraction, prompt_fingerprint
from .engine import ENGINE_VERSION, extract_document, extract_text
from .evaluate import score_gold
from .semantic import get_semantic_verifier, set_semantic_verifier
from .semantic_ai import AiprovidersSemanticVerifier, FixtureSemanticVerifier
from .semantic_nli import NliSemanticVerifier

_DEFAULT_MAX_CASES = 50
_DEFAULT_MAX_CHARS = 20000


class _MatrixConfig(TypedDict):
    modes: tuple[str, ...]
    semantic: bool
    nli: NotRequired[bool]


MATRIX: dict[str, _MatrixConfig] = {
    "A": {"modes": ("nlp_only",), "semantic": False},
    "B": {"modes": ("llm_only",), "semantic": False},
    "C": {"modes": ("hybrid",), "semantic": False},
    "D": {"modes": ("hybrid",), "semantic": True},
    "E": {"modes": ("hybrid",), "semantic": True, "nli": True},
}


def load_gold_cases(corpus_dir: Path) -> list[dict[str, Any]]:
    payload = json.loads((corpus_dir / "annotations.json").read_text(encoding="utf-8"))
    cases = []
    for case in payload.get("cases") or []:
        item = dict(case)
        if "gold" not in item:
            item["gold"] = {
                "assertions": [],
                "forbidden_officers": item.get("forbidden_officers") or [],
                "forbidden_actual_events": item.get("forbidden_actual_events") or [],
                "forbidden_actions": item.get("forbidden_actions") or [],
            }
        cases.append(item)
    return cases


def _new_benchmark_report(
    *,
    live: bool,
    provider: str,
    modes: tuple[str, ...],
    max_tokens: int | None,
) -> dict[str, Any]:
    return {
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


def _live_mode(live: bool, mode: str) -> bool:
    return live and mode != "nlp_only"


def _check_live_budget_before(
    live: bool, mode: str, spent: float, tokens_spent: int, max_cost: float | None, max_tokens: int | None
) -> None:
    if _live_mode(live, mode) and max_cost is not None and spent >= max_cost:
        raise ValueError("Live benchmark exceeded the cost budget.")
    if _live_mode(live, mode) and max_tokens is not None and tokens_spent >= max_tokens:
        raise ValueError("Live benchmark exceeded the token budget.")


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _result_usage(result: dict[str, Any]) -> tuple[Any, Any]:
    metrics = _mapping(result.get("metrics"))
    usage_info = _mapping(_mapping(result.get("ai")).get("usage"))
    usage = _known_number(metrics.get("total_cost"), usage_info.get("total_cost"))
    tokens = _known_number(metrics.get("total_tokens"), usage_info.get("total_tokens"))
    return usage, tokens


def _apply_live_cost(
    report: dict[str, Any],
    result: dict[str, Any],
    usage: Any,
    spent: float,
    max_cost: float | None,
) -> float:
    if usage is None:
        report["unknown_usage"] = True
        if max_cost is not None:
            ai_error = str((result.get("ai") or {}).get("error") or "")
            if ai_error:
                raise ValueError(f"Live benchmark stopped because the provider call failed: {ai_error}")
            raise ValueError("Live benchmark stopped because usage cost is unknown.")
        return spent
    spent += float(usage)
    if max_cost is not None and spent > max_cost:
        raise ValueError("Live benchmark exceeded the cost budget.")
    return spent


def _apply_live_tokens(
    report: dict[str, Any],
    tokens: Any,
    tokens_spent: int,
    max_tokens: int | None,
) -> int:
    if tokens is None:
        report["unknown_tokens"] = True
        if max_tokens is not None:
            raise ValueError("Live benchmark stopped because token usage is unknown.")
        return tokens_spent
    tokens_spent += int(tokens)
    if max_tokens is not None and tokens_spent > max_tokens:
        raise ValueError("Live benchmark exceeded the token budget.")
    return tokens_spent


def _mode_report(
    result: dict[str, Any], scored: dict[str, Any], case: dict[str, Any], proposal_rows: Any
) -> dict[str, Any]:
    metrics = _mapping(result.get("metrics"))
    ai_info = _mapping(result.get("ai"))
    mode_report = {
        "status": "scored",
        "score": scored,
        "ai_status": ai_info.get("status") or "",
        "ai_error": ai_info.get("error") or "",
        "fallback": metrics.get("fallback") or "",
        "model": ai_info.get("model") or "",
        "provider": ai_info.get("provider") or "",
        "duration_ms": metrics.get("ai_ms") or metrics.get("total_ms") or "",
    }
    if proposal_rows is not None:
        rows = proposal_rows(result, case)
        mode_report["proposal_actions"] = [row.get("action") for row in rows]
        mode_report["forbidden_proposals"] = _forbidden_proposals(case, rows)
    return mode_report


def _score_case_mode(
    corpus_dir: Path,
    case: dict[str, Any],
    text: str,
    pages: list[str] | None,
    *,
    mode: str,
    live: bool,
    fixture: dict[str, Any] | None,
    provider: str,
    proposal_rows: Any,
    report: dict[str, Any],
    spent: float,
    tokens_spent: int,
    max_cost: float | None,
    max_tokens: int | None,
) -> tuple[dict[str, Any], float, int]:
    _check_live_budget_before(live, mode, spent, tokens_spent, max_cost, max_tokens)
    result = _extract_case(
        corpus_dir,
        case,
        text,
        pages,
        mode=mode,
        live=live,
        fixture=fixture,
        provider=provider,
    )
    if result.get("status") == "skipped":
        return result, spent, tokens_spent
    result = _ensure_result_cost(_merge_semantic_usage(result), provider)
    scored = score_gold(result, case.get("gold") or {}, text)
    usage, tokens = _result_usage(result)
    if _live_mode(live, mode):
        spent = _apply_live_cost(report, result, usage, spent, max_cost)
        tokens_spent = _apply_live_tokens(report, tokens, tokens_spent, max_tokens)
    return _mode_report(result, scored, case, proposal_rows), spent, tokens_spent


def _score_benchmark_case(
    corpus_dir: Path,
    case: dict[str, Any],
    *,
    modes: tuple[str, ...],
    live: bool,
    fixture: dict[str, Any] | None,
    max_chars: int,
    max_cost: float | None,
    max_tokens: int | None,
    provider: str,
    proposal_rows: Any,
    report: dict[str, Any],
    spent: float,
    tokens_spent: int,
) -> tuple[float, int]:
    text, pages = _load_case(corpus_dir, case)
    if len(text) > max_chars:
        report["cases"].append({"id": case["id"], "status": "skipped", "reason": "max_chars"})
        return spent, tokens_spent
    case_report = {"id": case["id"], "critical": bool(case.get("critical")), "modes": {}}
    for mode in modes:
        mode_report, spent, tokens_spent = _score_case_mode(
            corpus_dir,
            case,
            text,
            pages,
            mode=mode,
            live=live,
            fixture=fixture,
            provider=provider,
            proposal_rows=proposal_rows,
            report=report,
            spent=spent,
            tokens_spent=tokens_spent,
            max_cost=max_cost,
            max_tokens=max_tokens,
        )
        case_report["modes"][mode] = mode_report
    report["cases"].append(case_report)
    return spent, tokens_spent


def _scored_mode_reports(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        mode_report
        for case in report["cases"]
        for mode_report in (case.get("modes") or {}).values()
        if isinstance(mode_report, dict) and mode_report.get("status") == "scored"
    ]


def _score_field(item: dict[str, Any], field: str) -> Any:
    return (item.get("score") or {}).get(field)


def _count_empty_extractions(scored_modes: list[dict[str, Any]]) -> int:
    return sum(1 for item in scored_modes if _score_field(item, "empty_extraction"))


def _count_fallbacks(scored_modes: list[dict[str, Any]]) -> int:
    return sum(1 for item in scored_modes if item.get("fallback"))


def _sum_score_field(scored_modes: list[dict[str, Any]], field: str) -> int:
    return sum(int(_score_field(item, field) or 0) for item in scored_modes)


def _count_skipped_live(report: dict[str, Any]) -> int:
    return sum(
        1
        for case in report["cases"]
        for mode_report in (case.get("modes") or {}).values()
        if isinstance(mode_report, dict) and mode_report.get("reason") == "live_disabled"
    )


def _mode_failed_critical(case: dict[str, Any], mode_report: Any) -> bool:
    if not case.get("critical") or not isinstance(mode_report, dict):
        return False
    return not (mode_report.get("score") or {}).get("critical_ok", True)


def _critical_failures(report: dict[str, Any]) -> list[Any]:
    return [
        case["id"]
        for case in report["cases"]
        for mode_report in (case.get("modes") or {}).values()
        if _mode_failed_critical(case, mode_report)
    ]


def _summarize_benchmark_report(report: dict[str, Any], spent: float, tokens_spent: int) -> None:
    report["spent"] = spent
    report["tokens_spent"] = tokens_spent
    scored_modes = _scored_mode_reports(report)
    report["empty_extractions"] = _count_empty_extractions(scored_modes)
    report["fallbacks"] = _count_fallbacks(scored_modes)
    report["evidence_ambiguous"] = _sum_score_field(scored_modes, "evidence_ambiguous")
    report["evidence_unlocated"] = _sum_score_field(scored_modes, "evidence_unlocated")
    report["skipped_live"] = _count_skipped_live(report)
    report["critical_failures"] = _critical_failures(report)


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
    matrix: tuple[str, ...] = (),
    semantic_fixture: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Score gold cases. Live provider calls stay off unless ``live`` is true."""
    if live and max_cost is None:
        raise ValueError("Live benchmark requires an explicit cost budget.")
    if live:
        _ensure_live_provider(provider)
    if matrix:
        return _run_matrix(
            corpus_dir,
            matrix=matrix,
            live=live,
            fixture=fixture,
            max_cases=max_cases,
            max_chars=max_chars,
            max_cost=max_cost,
            max_tokens=max_tokens,
            provider=provider,
            proposal_rows=proposal_rows,
            semantic_fixture=semantic_fixture,
        )
    cases = load_gold_cases(corpus_dir)[: max(max_cases, 0)]
    report = _new_benchmark_report(live=live, provider=provider, modes=modes, max_tokens=max_tokens)
    spent = 0.0
    tokens_spent = 0
    for case in cases:
        spent, tokens_spent = _score_benchmark_case(
            corpus_dir,
            case,
            modes=modes,
            live=live,
            fixture=fixture,
            max_chars=max_chars,
            max_cost=max_cost,
            max_tokens=max_tokens,
            provider=provider,
            proposal_rows=proposal_rows,
            report=report,
            spent=spent,
            tokens_spent=tokens_spent,
        )
    _summarize_benchmark_report(report, spent, tokens_spent)
    return report


def _load_case(corpus_dir: Path, case: dict[str, Any]) -> tuple[str, list[str] | None]:
    if case.get("text") and not case.get("text_file"):
        return str(case.get("text") or ""), None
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
    text_file = str(case.get("text_file") or "")
    path = corpus_dir / text_file if text_file else None
    if path is not None and path.suffix.casefold() == ".pdf":
        result = extract_document(path.read_bytes(), path.name, mode="nlp_only" if mode == "nlp_only" else mode)
    else:
        result = extract_text(text, mode="nlp_only" if mode == "nlp_only" else mode)
    if mode == "nlp_only":
        return result
    if live:
        _reset_verifier_usage()
        return enhance_extraction(result, pages or [text], enabled=True, mode=mode, provider=provider)
    payload = (fixture or {}).get(case["id"])
    if payload:
        return _enhance_with_fixture(result, pages or [text], payload, mode=mode)
    return {"status": "skipped", "reason": "live_disabled"}


def _reset_verifier_usage() -> None:
    verifier = get_semantic_verifier()
    if verifier is not None and hasattr(verifier, "usage"):
        setattr(verifier, "usage", {})


def _known_number(*values: Any) -> float | int | None:
    for value in values:
        if value is None or value == "":
            continue
        return value
    return None


def _ensure_result_cost(result: dict[str, Any], provider: str) -> dict[str, Any]:
    metrics = dict(result.get("metrics") or {})
    if metrics.get("total_cost") is not None:
        return result
    if not any(metrics.get(key) not in {None, ""} for key in ("input_tokens", "output_tokens", "total_tokens")):
        return result
    ai_info = _mapping(result.get("ai"))
    try:
        from aiproviders.pricing import estimate_cost
    except ImportError:
        return result
    estimated = estimate_cost(
        str(ai_info.get("provider") or provider or ""),
        str(ai_info.get("model") or ""),
        {
            "input_tokens": metrics.get("input_tokens") or 0,
            "output_tokens": metrics.get("output_tokens") or 0,
            "total_tokens": metrics.get("total_tokens") or 0,
            "total_cost": None,
        },
    )
    if not estimated or estimated.get("total_cost") is None:
        return result
    metrics["total_cost"] = estimated["total_cost"]
    metrics["cost_status"] = estimated.get("cost_status") or "estimated"
    updated = dict(result)
    updated["metrics"] = metrics
    return updated


def _merge_semantic_usage(result: dict[str, Any]) -> dict[str, Any]:
    verifier = get_semantic_verifier()
    usage = getattr(verifier, "usage", None)
    if not isinstance(usage, dict) or not usage:
        return result
    metrics = dict(result.get("metrics") or {})
    _add_token_usage(metrics, usage)
    _add_cost_usage(metrics, usage)
    merged = dict(result)
    merged["metrics"] = metrics
    semantic = dict(merged.get("semantic") or {})
    semantic["usage"] = dict(usage)
    merged["semantic"] = semantic
    return merged


def _add_token_usage(metrics: dict[str, Any], usage: dict[str, Any]) -> None:
    for key in ("input_tokens", "output_tokens", "total_tokens"):
        if key in usage or key in metrics:
            metrics[key] = int(metrics.get(key) or 0) + int(usage.get(key) or 0)


def _add_cost_usage(metrics: dict[str, Any], usage: dict[str, Any]) -> None:
    if usage.get("total_cost") is None and metrics.get("total_cost") is None:
        metrics["total_cost"] = None
        return
    if usage.get("total_cost") is not None or metrics.get("total_cost") is not None:
        metrics["total_cost"] = float(metrics.get("total_cost") or 0) + float(usage.get("total_cost") or 0)


def _offline_nli_classify(semantic_fixture: dict[str, Any] | None):
    verdicts = semantic_fixture or {}

    def classify(premise: str, hypothesis: str) -> str:
        for key, payload in verdicts.items():
            if key and (str(key) in premise or str(key) in hypothesis):
                if isinstance(payload, dict):
                    return str(payload.get("label") or "neutral")
                return str(payload or "neutral")
        return "neutral"

    return classify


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


def _enhance_with_fixture(
    result: dict[str, Any], pages: list[str], payload: dict[str, Any], *, mode: str
) -> dict[str, Any]:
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


def _run_matrix(
    corpus_dir: Path,
    *,
    matrix: tuple[str, ...],
    live: bool,
    fixture: dict[str, Any] | None,
    max_cases: int,
    max_chars: int,
    max_cost: float | None,
    max_tokens: int | None,
    provider: str,
    proposal_rows: Any,
    semantic_fixture: dict[str, Any] | None,
) -> dict[str, Any]:
    report: dict[str, Any] = {
        "engine_version": ENGINE_VERSION,
        "prompt_hash": prompt_fingerprint(),
        "live": live,
        "matrix": {},
        "critical_failures": [],
    }
    previous = None
    try:
        for key in matrix:
            config = MATRIX.get(key.upper())
            if config is None:
                raise ValueError(f"Unknown benchmark configuration {key!r}.")
            if config.get("nli") and live:
                set_semantic_verifier(NliSemanticVerifier())
            elif config.get("nli"):
                set_semantic_verifier(NliSemanticVerifier(classify=_offline_nli_classify(semantic_fixture)))
            elif config["semantic"] and live:
                set_semantic_verifier(AiprovidersSemanticVerifier(provider=provider))
            elif config["semantic"]:
                set_semantic_verifier(FixtureSemanticVerifier(semantic_fixture or {}, default="neutral"))
            else:
                set_semantic_verifier(None)
            scored = run_benchmark(
                corpus_dir,
                modes=config["modes"],
                live=live,
                fixture=fixture,
                max_cases=max_cases,
                max_chars=max_chars,
                max_cost=max_cost,
                max_tokens=max_tokens,
                provider=provider,
                proposal_rows=proposal_rows,
            )
            report["matrix"][key.upper()] = scored
            report["critical_failures"].extend(
                f"{key.upper()}:{item}" for item in scored.get("critical_failures") or []
            )
    finally:
        set_semantic_verifier(previous)
    return report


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
    parser.add_argument(
        "--matrix", action="append", dest="matrix", help="A, B, C, D or E. Repeatable. Offline unless --live."
    )
    parser.add_argument("--semantic-fixture", type=Path, help="JSON fixture of simulated verifier verdicts.")
    args = parser.parse_args(argv)
    if not args.run:
        print("Benchmark is disabled by default. Re-run with --run. Live calls also need --live and --max-cost.")
        return 2
    if args.corpus is None:
        print("A --corpus directory is required.")
        return 2
    fixture = json.loads(args.fixture.read_text(encoding="utf-8")) if args.fixture else None
    semantic_fixture = json.loads(args.semantic_fixture.read_text(encoding="utf-8")) if args.semantic_fixture else None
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
            matrix=tuple(args.matrix or ()),
            semantic_fixture=semantic_fixture,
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
