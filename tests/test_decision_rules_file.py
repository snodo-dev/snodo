"""The collected decision rules file stays in step with the records.

FILE: tests/test_decision_rules_file.py

``snodo adr rules`` turns the ``## Rules`` sections of the records in force
into ``docs/decisions/adr_protocol_rules.yml``.  These tests fail when that
file differs from what the records give, or when a record in force has no
``## Rules`` section, and show with a changed copy of a record that both
conditions are noticed.  They need no network and no model.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from snodo.validators.decision_rules import collect_rules, render_yaml

ROOT = Path(__file__).resolve().parents[1]
DECISIONS = ROOT / "docs" / "decisions"
RULES_FILE = DECISIONS / "adr_protocol_rules.yml"


def _problems(folder: Path, project_root: Path, output: Path) -> list[str]:
    """What is wrong with the rules file for *folder*, with what to do next."""
    rule_set = collect_rules(folder, project_root)
    problems: list[str] = []
    if rule_set.missing:
        listing = ", ".join(rule_set.missing)
        problems.append(
            f"Records in force with no '## Rules' section: {listing}. "
            "Add a '## Rules' section to each record."
        )
    expected = render_yaml(rule_set)
    try:
        actual = output.read_text(encoding="utf-8")
    except OSError:
        actual = None
    if actual != expected:
        problems.append(
            f"{output.name} is out of date. Run 'snodo adr rules' to update it."
        )
    return problems


def test_decision_rules_file_matches_the_records():
    problems = _problems(DECISIONS, ROOT, RULES_FILE)
    assert problems == [], "\n".join(problems)


def test_changed_copy_of_a_record_is_noticed(tmp_path):
    decisions = tmp_path / "docs" / "decisions"
    shutil.copytree(DECISIONS, decisions)
    rules_file = decisions / RULES_FILE.name
    record = decisions / "085-agents-read-the-rules-of-decisions.md"

    original = record.read_text(encoding="utf-8")
    record.write_text(
        original.replace(
            "Every record in force has a Rules section.",
            "Every record in force has a Rules section, changed.",
            1,
        ),
        encoding="utf-8",
    )
    stale = _problems(decisions, tmp_path, rules_file)
    assert any("Run 'snodo adr rules'" in problem for problem in stale), stale

    rules_start = original.index("## Rules")
    record.write_text(original[:rules_start] + "## Decision\n", encoding="utf-8")
    missing = _problems(decisions, tmp_path, rules_file)
    assert any("## Rules" in problem and "Add" in problem for problem in missing), (
        missing
    )
