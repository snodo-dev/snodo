"""Regression tests for plan detail windows spanning multiple runs."""

import yaml

from snodo.infrastructure import plan_detail


def write_plan(tmp_path):
    directory = tmp_path / ".snodo" / "plans" / "example"
    directory.mkdir(parents=True)
    (directory / "plan.yml").write_text(yaml.safe_dump({
        "name": "example", "intent": "Build it",
        "waves": [{"id": 1, "tasks": ["a"]}, {"id": 2, "tasks": ["b"]},
                  {"id": 3, "tasks": ["c"]}],
    }), encoding="utf-8")


def setup_readers(monkeypatch, runs, events):
    def read_runs(project, task):
        return runs.get(task, [])

    def audit(project, name, task_ids, since=None, until=None, limit=2000):
        return [event for event in events if (since is None or event["t"] >= since)
                and (until is None or event["t"] <= until)]

    def siblings(*args):
        return {"intent_known": False, "siblings": []}

    monkeypatch.setattr(plan_detail, "read_task_runs", read_runs)
    monkeypatch.setattr(plan_detail, "read_plan_events", audit)
    monkeypatch.setattr(plan_detail, "sibling_plans", siblings)


def test_window_includes_all_plan_runs_and_excludes_stale_records(tmp_path, monkeypatch):
    write_plan(tmp_path)
    stale = {"started_at": 699, "completed_at": 750, "status": "done"}
    runs = {
        task: [{"started_at": t + 10, "completed_at": t + 100, "status": "done"}]
        for task, t in zip(("a", "b", "c"), (1000, 2000, 3000), strict=True)
    }
    runs["a"].insert(0, stale)
    events = [{"type": "dispatch", "t": 699}]
    for t in (1000, 2000, 3000):
        events.extend({"type": kind, "t": t + offset} for kind, offset in (
            ("plan_run", 0), ("dispatch", 10), ("validate", 50), ("task_merged", 90)))
    setup_readers(monkeypatch, runs, events)

    detail = plan_detail.build_plan_detail(tmp_path, "example")

    assert detail["run_window"] == {"start": 700, "end": 3100}
    assert detail["tasks"]["a"]["runs"] == runs["a"][1:]
    assert detail["tasks"]["b"]["runs"] == runs["b"]
    assert detail["tasks"]["c"]["runs"] == runs["c"]
    assert detail["events"] == events[1:]


def test_single_plan_run_keeps_existing_window(tmp_path, monkeypatch):
    write_plan(tmp_path)
    runs = {"a": [{"started_at": 1010, "completed_at": 1100, "status": "done"}]}
    events = [{"type": "plan_run", "t": 1000}, {"type": "dispatch", "t": 1010}]
    setup_readers(monkeypatch, runs, events)

    detail = plan_detail.build_plan_detail(tmp_path, "example")

    assert detail["run_window"] == {"start": 700, "end": 1100}
    assert detail["tasks"]["a"]["runs"] == runs["a"]
    assert detail["events"] == events
