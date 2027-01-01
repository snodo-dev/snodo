"""Reviews on the Now route: counts, running rows, liveness and unavailable."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from snodo.infrastructure import review_runs
from snodo.infrastructure.review_runs import (
    finish_review_run,
    start_review_run,
    update_review_run,
)
from snodo.web.routes_now import build_now

NOW = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)


def _project(path: Path) -> Path:
    path.mkdir(parents=True)
    (path / ".snodo").mkdir()
    return path


def _home(tmp_path: Path, monkeypatch) -> Path:
    home = tmp_path / "snodo-home"
    home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(home))
    return home


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def test_route_counts_reviews_in_window_and_lists_running_review_fields(
    tmp_path: Path, monkeypatch
) -> None:
    _home(tmp_path, monkeypatch)
    project = _project(tmp_path / "project")
    running = start_review_run(
        project, base="a" * 40, head="b" * 40, models=["model-a", "model-b"],
        now=NOW - timedelta(seconds=120), ci=True,
    )
    update_review_run(running["id"], models=[
        {"model": "model-a", "steps": 2, "answered": True},
        {"model": "model-b", "steps": 1, "answered": False},
    ])
    done = start_review_run(
        project, pull_request=17, models=["model-c"],
        now=NOW - timedelta(hours=2), ci=False,
    )
    finish_review_run(done["id"], status="complete", findings=3,
                      now=NOW - timedelta(seconds=30))
    failed = start_review_run(
        project, base="c" * 40, head="d" * 40, models=["model-d"],
        now=NOW - timedelta(minutes=10), ci=False,
    )
    finish_review_run(failed["id"], status="failed", findings=0,
                      now=NOW - timedelta(minutes=1))
    old = start_review_run(
        project, base="e" * 40, head="f" * 40, models=["model-e"],
        now=NOW - timedelta(days=3), ci=False,
    )
    finish_review_run(old["id"], status="complete", findings=1,
                      now=NOW - timedelta(days=2))

    result = build_now([SimpleNamespace(name="project", path=project)], NOW)

    assert result["counters"]["reviews"] == {"count": 3, "running": 1, "completed": 1}
    assert result["counters"]["recons"] == {"count": 0, "running": 0, "completed": 0}
    rows = result["projects"][0]["reviews"]
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == running["id"]
    assert row["base"] == "aaaaaaa"
    assert row["head"] == "bbbbbbb"
    assert "pull_request" not in row
    assert row["models"] == [
        {"model": "model-a", "steps": 2, "answered": True},
        {"model": "model-b", "steps": 1, "answered": False},
    ]
    assert row["elapsed_seconds"] == 120
    assert row["ci"] is True


def test_running_review_with_pull_request_reports_the_number(
    tmp_path: Path, monkeypatch
) -> None:
    _home(tmp_path, monkeypatch)
    project = _project(tmp_path / "project")
    running = start_review_run(
        project, pull_request=2643, models=["model-a"],
        now=NOW - timedelta(seconds=45), ci=False,
    )

    result = build_now([SimpleNamespace(name="project", path=project)], NOW)

    row = result["projects"][0]["reviews"][0]
    assert row["id"] == running["id"]
    assert row["pull_request"] == 2643
    assert "base" not in row
    assert "head" not in row
    assert row["elapsed_seconds"] == 45
    assert row["ci"] is False


def test_running_review_keeps_its_project_working(tmp_path: Path, monkeypatch) -> None:
    _home(tmp_path, monkeypatch)
    project = _project(tmp_path / "project")
    start_review_run(
        project, base="a" * 40, head="b" * 40, models=["model-a"],
        now=NOW - timedelta(seconds=30), ci=False,
    )

    result = build_now([SimpleNamespace(name="project", path=project)], NOW)

    row = result["projects"][0]
    assert row["liveness"] == "working"
    assert row["last_activity_at"] == (NOW - timedelta(seconds=30)).isoformat()
    assert len(row["reviews"]) == 1


def test_unreadable_review_records_show_reviews_unavailable_and_keep_the_rest(
    tmp_path: Path, monkeypatch
) -> None:
    _home(tmp_path, monkeypatch)
    project = _project(tmp_path / "project")
    plan = project / ".snodo" / "plans" / "build"
    _write_json(plan / "status.json", {"tasks": {"task-a": "in_progress"}})
    (plan / "plan.yml").write_text(
        "intent: test\nwaves:\n  - id: one\n    tasks: [task-a]\n", encoding="utf-8",
    )
    job = project / ".snodo" / "jobs" / "job-a"
    _write_json(job / "task.json", {"task_id": "task-a", "plan_name": "build"})
    _write_json(job / "state.json", {"status": "running", "started_at": (NOW - timedelta(seconds=20)).timestamp()})
    done = start_review_run(
        project, base="a" * 40, head="b" * 40, models=["model-a"],
        now=NOW - timedelta(hours=1), ci=False,
    )
    finish_review_run(done["id"], status="complete", findings=0,
                      now=NOW - timedelta(minutes=5))
    before = build_now([SimpleNamespace(name="project", path=project)], NOW)

    def fail() -> Path:
        raise OSError("reviews unavailable")

    monkeypatch.setattr(review_runs, "reviews_dir", fail)
    result = build_now([SimpleNamespace(name="project", path=project)], NOW)

    assert result["counters"]["reviews"] is None
    for key in ("projects_active", "plans", "queues", "waves", "tasks", "recons"):
        assert result["counters"][key] == before["counters"][key]
    row = result["projects"][0]
    assert row["liveness"] == before["projects"][0]["liveness"] == "working"
    assert row["plans"] == before["projects"][0]["plans"]
    assert row["outside_plan"] == before["projects"][0]["outside_plan"]
    assert row["reviews"] == []
    assert result["waiting"] == before["waiting"]


def test_review_rows_precede_plans_in_single_and_all_projects() -> None:
    import runpy

    helpers = runpy.run_path(str(Path(__file__).with_name("test_static_now_all_projects.py")))
    payload = helpers["_payload"](
        "project", plans=[helpers["_plan"]("first-plan")],
        reviews=[{"id": "review-1", "pull_request": 17, "models": [], "ci": True}],
    )
    for all_projects in (False, True):
        result = helpers["_run"](r"""
window.snodoProject = {
  isAll: () => DATA.all,
  query: () => "",
  chosen: () => "project",
  load: async () => [{name: "project", path: "/project", current: true}],
};
global.fetch = async () => ({ok: true, json: async () => DATA.payload});
const container = new Node("main");
await window.snodoViews.now(container);
await flush();
const project = container.querySelector(".now-project");
const nodes = all(project);
const review = project.querySelector(".now-review");
const plan = project.querySelector(".now-plan");
console.log(JSON.stringify({
  reviewBeforePlan: nodes.indexOf(review) < nodes.indexOf(plan),
  reviewFound: !!review, planFound: !!plan, reviewVisible: visible(review),
  text: textOf(project),
}));
""", {"payload": payload, "all": all_projects})
        assert result["reviewFound"] and result["planFound"]
        assert result["reviewBeforePlan"] and result["reviewVisible"]
        assert "PR #17" in result["text"]
        assert "CI" in result["text"]


def test_review_only_project_is_not_empty_in_either_view() -> None:
    import runpy

    helpers = runpy.run_path(str(Path(__file__).with_name("test_static_now_all_projects.py")))
    payload = helpers["_payload"]("project", reviews=[{"id": "review-1", "models": []}])
    for all_projects in (False, True):
        result = helpers["_run"](r"""
window.snodoProject = {
  isAll: () => DATA.all, query: () => "", chosen: () => "project",
  load: async () => [{name: "project", path: "/project", current: true}],
};
global.fetch = async () => ({ok: true, json: async () => DATA.payload});
const container = new Node("main");
await window.snodoViews.now(container);
await flush();
const project = container.querySelector(".now-project");
console.log(JSON.stringify({text: textOf(project), visible: visible(project.querySelector(".now-review"))}));
""", {"payload": payload, "all": all_projects})
        assert result["visible"]
        assert "Nothing is running." not in result["text"]
