"""Tests for the read-only plan detail view."""

import json
import subprocess

import pytest
import yaml

from snodo.web.plan_detail_view import build_plan_detail


def write_plan(tmp_path, *, archive=False, intent_ref=None):
    directory = tmp_path / ".snodo" / ("plans-archive" if archive else "plans") / "example"
    directory.mkdir(parents=True)
    (directory / "plan.yml").write_text(yaml.safe_dump({
        "name": "example", "intent": "Build it", "intent_ref": intent_ref,
        "waves": [{"id": 1, "tasks": ["a", "b"]},
                  {"id": 2, "depends_on": [1], "tasks": ["c"]}],
    }), encoding="utf-8")
    return directory


def test_complete_plan(tmp_path):
    directory = write_plan(tmp_path, intent_ref="int_123abc")
    intents = tmp_path / ".snodo" / "intents" / "int_123abc"
    intents.mkdir(parents=True)
    (intents / "intent.json").write_text(json.dumps({"id": "int_123abc", "text": "Recorded intent"}))
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=Test", "-c", "user.email=test@example.com",
                    "commit", "--allow-empty", "-qm", "initial"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "branch", "integration"], check=True)
    (directory / "status.json").write_text(json.dumps({
        "tasks": {"a": "completed", "b": {"status": "running"}},
        "integration": {"branch": "integration", "base_branch": "main", "base_sha": "abc"},
    }))
    assert build_plan_detail(tmp_path, "example") == {
        "run_window": {"start": None, "end": None}, "events": [], "validators": {}, "validator_models": {}, "validator_selection": {}, "now": {"b": {"job_id": "", "model": "", "source": "", "files": [], "last_line": ""}},
        "usage": {"input_tokens": None, "output_tokens": None, "generation_seconds": None, "calls": 0}, "siblings": {"intent_known": True, "siblings": []},
        "name": "example", "intent": "Build it", "intent_ref": "int_123abc",
        "intent_text": "Recorded intent", "delivery": "in_main",
        "integration": {"branch": "integration", "base_branch": "main", "base_sha": "abc"},
        "waves": [{"id": 1, "depends_on": [], "tasks": ["a", "b"]},
                  {"id": 2, "depends_on": [1], "tasks": ["c"]}],
        "tasks": {"a": {"status": "completed", "wave": 1, "runs": []}, "b": {"status": "running", "wave": 1, "runs": []},
                  "c": {"status": "pending", "wave": 2, "runs": []}},
    }


@pytest.mark.parametrize("name", ["../example", ".hidden", "a..b", "missing", "x/y"])
def test_unsafe_or_unknown(tmp_path, name):
    assert build_plan_detail(tmp_path, name) is None


def test_missing_status_and_unknown_intent(tmp_path):
    write_plan(tmp_path, intent_ref="int_000000")
    detail = build_plan_detail(tmp_path, "example")
    assert detail["intent_text"] is None
    assert detail["integration"] == {"branch": None, "base_branch": None, "base_sha": None}
    assert detail["delivery"] == "no_branch"
    assert all(task["status"] == "pending" for task in detail["tasks"].values())


def test_archive_and_live_precedence(tmp_path):
    archive = write_plan(tmp_path, archive=True)
    assert build_plan_detail(tmp_path, "example")["intent"] == "Build it"
    live = write_plan(tmp_path)
    (live / "plan.yml").write_text("intent: Live\nwaves: []\n")
    assert build_plan_detail(tmp_path, "example")["intent"] == "Live"
    assert archive.is_dir()


def test_unreadable_and_malformed_files(tmp_path):
    directory = write_plan(tmp_path)
    (directory / "plan.yml").write_text("waves: [invalid\n")
    (directory / "status.json").write_text("not json")
    detail = build_plan_detail(tmp_path, "example")
    assert detail["intent"] == ""
    assert detail["waves"] == []
    assert detail["tasks"] == {}


def test_symlinked_plan_and_files_do_not_escape(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "plan.yml").write_text("intent: secret")
    plans = tmp_path / ".snodo" / "plans"
    plans.mkdir(parents=True)
    (plans / "example").symlink_to(outside, target_is_directory=True)
    assert build_plan_detail(tmp_path, "example") is None
    (plans / "example").unlink()
    (plans / "example").mkdir()
    (plans / "example" / "plan.yml").symlink_to(outside / "plan.yml")
    assert build_plan_detail(tmp_path, "example")["intent"] == ""


def test_run_details_are_scoped(tmp_path, monkeypatch):
    from snodo.infrastructure import plan_detail

    write_plan(tmp_path, intent_ref="int_123abc")
    runs = {
        "a": [{"started_at": 100, "completed_at": 150, "status": "done"},
              {"started_at": 1010, "completed_at": 1100, "status": "done"}],
        "b": [{"started_at": 1020, "completed_at": 1200, "status": "done"}],
    }
    monkeypatch.setattr(plan_detail, "read_task_runs", lambda project, task: runs.get(task, []))
    def audit(project, name, task_ids, since=None, until=None, limit=2000):
        events = [{"type": "plan_run", "t": 1000}, {"type": "dispatch", "t": 1050}]
        return [event for event in events if (since is None or event["t"] >= since)
                and (until is None or event["t"] <= until)]
    monkeypatch.setattr(plan_detail, "read_plan_events", audit)
    siblings = {"intent_known": True, "siblings": [{"name": "other"}]}
    monkeypatch.setattr(plan_detail, "sibling_plans", lambda *args: siblings)
    detail = build_plan_detail(tmp_path, "example")
    assert detail["run_window"] == {"start": 700, "end": 1200}
    assert detail["tasks"]["a"]["runs"] == runs["a"][1:]
    assert detail["tasks"]["b"]["runs"] == runs["b"]
    assert len(detail["events"]) == 2
    assert detail["siblings"] == siblings


@pytest.mark.parametrize("failed", ["read_task_runs", "read_plan_events", "sibling_plans"])
def test_reader_failure_is_isolated(tmp_path, monkeypatch, failed):
    from snodo.infrastructure import plan_detail

    write_plan(tmp_path)
    monkeypatch.setattr(plan_detail, "read_task_runs", lambda *args: [
        {"started_at": 1000, "completed_at": 1100, "status": "done"}])
    monkeypatch.setattr(plan_detail, "read_plan_events", lambda *args, **kwargs: [
        {"type": "plan_run", "t": 1000}])
    monkeypatch.setattr(plan_detail, "sibling_plans", lambda *args: {"intent_known": True, "siblings": [1]})
    def fail(*args, **kwargs):
        raise OSError("unavailable")
    monkeypatch.setattr(plan_detail, failed, fail)
    detail = build_plan_detail(tmp_path, "example")
    assert bool(detail["tasks"]["a"]["runs"]) == (failed != "read_task_runs")
    assert bool(detail["events"]) == (failed != "read_plan_events")
    assert bool(detail["siblings"]["siblings"]) == (failed != "sibling_plans")


def test_running_and_fallback_start(tmp_path, monkeypatch):
    from snodo.infrastructure import plan_detail

    directory = write_plan(tmp_path)
    (directory / "status.json").write_text(json.dumps({"tasks": {"a": "in_progress"}}))
    monkeypatch.setattr(plan_detail, "read_task_runs", lambda *args: [
        {"started_at": 1000, "completed_at": None, "status": "in_progress"}])
    detail = build_plan_detail(tmp_path, "example")
    assert detail["run_window"] == {"start": 700, "end": None}
