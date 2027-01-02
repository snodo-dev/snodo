"""CI test matrix, shared test runs, coverage, and superseded-run behavior.

Python 3.12 runs the full test gate in four shares for every push and pull
request. Python 3.13 adds the same tests without coverage on pushes to main and
on a weekly schedule. A running main run finishes, while GitHub keeps only the
newest waiting push; other refs also cancel a running superseded run.
"""

import fnmatch
import json
import re
from pathlib import Path

import yaml

from scripts.ci_test_share import SHARE_COUNT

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
    # The Python-version leg retains its event-dependent values.
    assert data["jobs"]["test"].get("name") is not None


def test_test_shares_come_from_the_script_and_do_not_fail_fast():
    data = _ci()
    job = data["jobs"]["test"]
    assert job["needs"] == "test_shares"
    assert job["strategy"]["fail-fast"] is False
    assert job["strategy"]["matrix"]["share"] == (
        "${{ fromJSON(needs.test_shares.outputs.matrix) }}"
    )
    # Without this the matrix is empty on GitHub and no test runs at all.
    assert data["jobs"]["test_shares"]["outputs"] == {
        "matrix": "${{ steps.shares.outputs.matrix }}"
    }
    setup_steps = data["jobs"]["test_shares"]["steps"]
    assert any(
        "scripts/ci_test_share.py --matrix" in step.get("run", "")
        for step in setup_steps
    )
    assert SHARE_COUNT == 4
    upload = next(
        step
        for step in job["steps"]
        if step.get("uses", "").startswith("actions/upload-artifact@")
    )
    assert upload["with"]["include-hidden-files"] is True


def test_each_share_names_its_coverage_file_as_the_upload_expects():
    steps = _ci()["jobs"]["test"]["steps"]
    run = next(step for step in steps if step.get("name") == "Test share")
    upload = next(step for step in steps if "upload-artifact" in step.get("uses", ""))
    name = run["env"]["COVERAGE_FILE"]
    assert "${{ matrix.share }}" in name
    assert fnmatch.fnmatchcase(name, upload["with"]["path"])


def test_coverage_needs_all_test_shares_and_combines_every_part():
    data = _ci()
    coverage = data["jobs"]["coverage"]
    assert coverage["needs"] == "test"
    assert coverage["if"] == "always()"
    run_text = "\n".join(
        step.get("run", "") for step in coverage["steps"] if isinstance(step, dict)
    )
    assert "scripts/ci_test_share.py --list-shares" in run_text
    assert "coverage combine" in run_text
    assert "Missing coverage part" in run_text
    assert "enforce_patch_coverage.py" in run_text
    assert "--fail-under=80" in run_text


def test_only_coverage_job_has_an_identity_token():
    for job_id, job in _ci()["jobs"].items():
        permissions = job.get("permissions", {})
        if job_id == "coverage":
            assert permissions.get("id-token") == "write"
        else:
            assert "id-token" not in permissions, job_id


def test_ci_cancels_superseded_runs_except_on_main():
    data = _ci()
    concurrency = data["concurrency"]
    group = concurrency["group"]
    assert "github.workflow" in group and "github.ref" in group
    cancel = concurrency["cancel-in-progress"]
    assert _eval_expression(cancel, event="push", ref="refs/heads/feature") is True
    assert _eval_expression(cancel, event="pull_request", ref="refs/pull/7/merge") is True
    assert _eval_expression(cancel, event="push", ref="refs/heads/main") is False
    assert _eval_expression(cancel, event="schedule", ref="refs/heads/main") is False
    comment = WORKFLOW.read_text(encoding="utf-8").split("concurrency:", 1)[0]
    assert "running run is allowed to finish" in comment
    assert "only the newest waiting push" in comment
