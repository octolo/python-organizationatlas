from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from django_organizationatlas.services.proposals import _proposal_rows
from organizationatlas.extraction import extract_text
from organizationatlas.extraction.benchmark import load_gold_cases

GOLD_DIR = Path(__file__).resolve().parents[2] / "python-organizationatlas" / "tests" / "corpus" / "gold"


def test_benchmark_command_stays_disabled_by_default():
    with pytest.raises(CommandError, match="disabled by default"):
        call_command("benchmark_extraction")


def test_live_benchmark_command_requires_a_cost_budget():
    with pytest.raises(CommandError, match="budget"):
        call_command("benchmark_extraction", run=True, live=True, corpus=str(GOLD_DIR))


@pytest.mark.django_db
def test_gold_critical_cases_do_not_create_forbidden_proposals():
    document = type("GoldDocument", (), {"pk": 0})()
    for case in load_gold_cases(GOLD_DIR):
        if not case.get("critical") or not str(case["text_file"]).endswith(".txt"):
            continue
        text = (GOLD_DIR / case["text_file"]).read_text(encoding="utf-8")
        rows = _proposal_rows(extract_text(text), event_date="", include_events=True, document=document)
        actions = {row.get("action") for row in rows}
        for action in case["gold"].get("forbidden_actions") or []:
            if action.startswith("add_event:"):
                event = action.split(":", 1)[1]
                assert not any(
                    row.get("action") == "add_event" and event in str(row.get("title") or "")
                    for row in rows
                ), case["id"]
            else:
                assert action not in actions, case["id"]
