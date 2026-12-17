"""CI test matrix by event, weekly schedule, and superseded-run cancellation.

FILE: tests/golden/test_ci_matrix.py

Python 3.12 runs the full test gate for every push and pull request. Python
3.13 adds coverage only on pushes to main and on a weekly schedule, where the
release workflow's 3.12-only run does not reach it. A newer push to the same
branch cancels the superseded run, except on main, whose runs always finish.
"""

import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"


def _ci() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _on(data: dict) -> dict:
    # PyYAML is YAML 1.1 and reads the key `on` as the boolean True.
    return data.get("on", data.get(True))


def _eval_expression(value: str, *, event: str, ref: str):
    """Evaluate the small GitHub expression subset used by ci.yml."""
    assert value.startswith("${{") and value.endswith("}}"), value
    expression = value[3:-2]
    expression = re.sub(r"\bgithub\.event_name\b", "event", expression)
    expression = re.sub(r"\bgithub\.ref\b", "ref", expression)
    expression = expression.replace("&&", " and ").replace("||", " or ")
    expression = re.sub(r"\bfromJSON\b", "from_json", expression)
    return eval(  # noqa: S307 - fixed workflow expression, no untrusted input
        expression,
        {"__builtins__": {}},
        {"event": event, "ref": ref, "from_json": json.loads},
    )


def _matrix_for(data: dict, *, event: str, ref: str) -> list[str]:
    job = data["jobs"]["test"]
    matrix = job["strategy"]["matrix"]
    value = matrix["python-version"]
    if isinstance(value, str):
        return _eval_expression(value, event=event, ref=ref)
    return value


def test_ci_has_a_weekly_schedule():
    schedule = _on(_ci())["schedule"]
    assert isinstance(schedule, list) and schedule
    cron = schedule[0]["cron"]
    fields = cron.split()
    assert len(fields) == 5, cron
    # A fixed day-of-week field makes this a weekly run, not a daily one.
    assert fields[4] != "*", cron


def test_ci_matrix_by_event():
    data = _ci()
    assert _matrix_for(data, event="push", ref="refs/heads/feature") == ["3.12"]
    assert _matrix_for(data, event="pull_request", ref="refs/pull/7/merge") == ["3.12"]
    assert _matrix_for(data, event="push", ref="refs/heads/main") == ["3.12", "3.13"]
    assert _matrix_for(data, event="schedule", ref="refs/heads/main") == ["3.12", "3.13"]
    # The 3.12 leg keeps the default job name `test (3.12)`.
    assert data["jobs"]["test"].get("name") in (None, "test (${{ matrix.python-version }})")


def test_ci_cancels_superseded_runs_except_on_main():
    concurrency = _ci()["concurrency"]
    group = concurrency["group"]
    assert "github.workflow" in group and "github.ref" in group
    cancel = concurrency["cancel-in-progress"]
    assert _eval_expression(cancel, event="push", ref="refs/heads/feature") is True
    assert _eval_expression(cancel, event="pull_request", ref="refs/pull/7/merge") is True
    assert _eval_expression(cancel, event="push", ref="refs/heads/main") is False
    assert _eval_expression(cancel, event="schedule", ref="refs/heads/main") is False
