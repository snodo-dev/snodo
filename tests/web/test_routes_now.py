"""Tests for the read-only dashboard Now route."""

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from snodo.web.routes_now import build_now, handler


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def git(path: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()


def repo(path: Path) -> None:
    path.mkdir()
    git(path, "init", "-b", "main")
    git(path, "config", "user.email", "test@example.com")
    git(path, "config", "user.name", "Test")
    (path / "tracked.txt").write_text("base")
    git(path, "add", "tracked.txt")
    git(path, "commit", "-m", "base")


def seed_plan(path: Path, name: str, tasks: dict, waves: list | None = None) -> None:
    root = path / ".snodo" / "plans" / name
    write_json(root / "status.json", {"tasks": tasks})
    wave_text = "".join(
        f"  - id: {wave['id']}\n    tasks: [{', '.join(wave['tasks'])}]\n"
        for wave in (waves or [])
    )
    (root / "plan.yml").write_text("intent: test\nwaves:\n" + wave_text, encoding="utf-8")
    # Make filesystem activity deterministic for the fixed test clock.
    import os
    os.utime(root / "status.json", (950, 950))


def seed_job(path: Path, job_id: str, task_id: str, started_at: float, *,
             status: str = "running", created_at: float | None = None,
             queues: str | None = None, job_type: str | None = None,
             task_plan: str | None = None) -> None:
    root = path / ".snodo" / "jobs" / job_id
    task = {"task_id": task_id}
    if task_plan is not None:
        task["task_plan"] = task_plan
    if queues is not None:
        task["queue_run"] = True
        task["queues"] = queues
    write_json(root / "task.json", task)
    state = {"status": status, "started_at": started_at}
    if created_at is not None:
        state["created_at"] = created_at
    if job_type is not None:
        state["job_type"] = job_type
    write_json(root / "state.json", state)


def test_route_returns_contract_aggregates_and_orders_projects(tmp_path: Path) -> None:
    active = tmp_path / "active"
    repo(active)
    seed_plan(active, "build", {"task-1": "in_progress"}, [{"id": "one", "tasks": ["task-1"]}])
    seed_job(active, "job-1", "task-1", 900)
    quiet = tmp_path / "quiet"
    repo(quiet)
    (quiet / ".snodo").mkdir()
    result = build_now([SimpleNamespace(name="quiet", path=quiet), SimpleNamespace(name="active", path=active)], 1000)

    assert set(result) == {"window_hours", "generated_at", "counters", "projects", "waiting"}
    assert result["window_hours"] == 24
    assert result["generated_at"] == "1970-01-01T00:16:40+00:00"
    assert result["counters"] == {
        "projects_active": 2, "plans": 1, "queues": 0, "waves": 1,
        "tasks": {"count": 2, "by_status": {"in_progress": 1, "running": 1}},
        "recons": {"count": 0, "running": 0, "completed": 0},
        "reviews": {"count": 0, "running": 0, "completed": 0}, "commits": 2,
    }
    assert [p["name"] for p in result["projects"]] == ["active", "quiet"]
    project = result["projects"][0]
    assert set(project) == {"name", "liveness", "last_activity_at", "plans", "outside_plan", "reviews"}
    assert project["liveness"] == "working"
    plan = project["plans"][0]
    assert set(plan) == {"name", "wave", "waves", "last_activity_at", "wave_groups"}
    assert plan["wave_groups"] == [{"id": 1, "total": 1, "status_counts": {"in_progress": 1},
        "tasks": [{"task_id": "task-1", "status": "in_progress", "job": {"job_id": "job-1"}, "elapsed_seconds": 100}]}]
    assert result["projects"][1]["liveness"] == "no_recent_signal"
    assert result["projects"][1]["plans"] == []


def test_running_plan_lists_job_and_idle_project_has_no_plans(tmp_path: Path) -> None:
    active = tmp_path / "active"
    repo(active)
    seed_plan(active, "build", {"task-1": "in_progress"}, [{"id": "one", "tasks": ["task-1"]}])
    seed_job(active, "job-1", "task-1", 900)
    idle = tmp_path / "idle"
    repo(idle)
    (idle / ".snodo").mkdir()

    result = build_now([
        SimpleNamespace(name="active", path=active),
        SimpleNamespace(name="idle", path=idle),
    ], 1000)

    active_plan = next(project for project in result["projects"] if project["name"] == "active")["plans"][0]
    assert active_plan["wave_groups"][0]["tasks"][0]["job"] == {"job_id": "job-1"}
    idle_project = next(project for project in result["projects"] if project["name"] == "idle")
    assert idle_project["plans"] == []


def test_finished_unmerged_plan_and_tracked_modifications_wait(tmp_path: Path) -> None:
    path = tmp_path / "repo"
    repo(path)
    seed_plan(path, "finished", {"task-1": "completed"})
    write_json(path / ".snodo" / "plans" / "finished" / "status.json", {
        "tasks": {"task-1": "completed"}, "integration": {"branch": "plan/finished"},
    })
    git(path, "checkout", "-b", "plan/finished")
    (path / "tracked.txt").write_text("branch change")
    git(path, "commit", "-am", "branch change")
    git(path, "checkout", "main")
    (path / "tracked.txt").write_text("modified")
    (path / "untracked.txt").write_text("untracked")

    result = build_now([SimpleNamespace(name="repo", path=path)], 1000)

    assert {item["kind"] for item in result["waiting"]} == {"not_in_main", "uncommitted"}
    uncommitted = next(item for item in result["waiting"] if item["kind"] == "uncommitted")
    assert uncommitted["files"] == ["tracked.txt"]


def test_unreadable_project_does_not_break_response(tmp_path: Path) -> None:
    result = build_now([SimpleNamespace(name="broken", path=tmp_path / "missing")], 1000)
    assert result["projects"] == [{"name": "broken", "liveness": "no_recent_signal", "last_activity_at": None, "plans": [], "outside_plan": [], "reviews": []}]
    assert result["counters"]["queues"] is None
    assert result["counters"]["commits"] is None
    assert result["counters"]["recons"] is None
    assert result["counters"]["reviews"] is None


def test_handler_returns_json_200(tmp_path: Path) -> None:
    application = Starlette(routes=[Route("/now", handler, methods=["GET"])])
    application.state.projects = [SimpleNamespace(name="empty", path=tmp_path / "absent")]
    response = TestClient(application).get("/now")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"window_hours", "generated_at", "counters", "projects", "waiting"}


def test_slow_now_collection_does_not_block_spec_route(monkeypatch, tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from snodo.web.routes_spec import handler as spec_handler

    entered = Event()
    release = Event()

    def blocked_build(_projects, _now):
        entered.set()
        assert release.wait(timeout=5)
        return {"unchanged": True}

    monkeypatch.setattr("snodo.web.routes_now.build_now", blocked_build)
    app = Starlette(routes=[
        Route("/now", handler, methods=["GET"]),
        Route("/spec", spec_handler, methods=["GET"]),
    ])
    app.state.projects = [SimpleNamespace(name="demo", path=tmp_path)]
    (tmp_path / ".snodo" / "plans" / "plan" / "wave_1").mkdir(parents=True)
    (tmp_path / ".snodo" / "plans" / "plan" / "wave_1" / "task_task.md").write_text("spec")

    with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
        now_response = pool.submit(client.get, "/now")
        assert entered.wait(timeout=5)
        spec_response = client.get("/spec", params={"project": "demo", "plan": "plan", "task": "task"})
        assert spec_response.status_code == 200
        assert spec_response.json()["markdown"] == "spec"
        release.set()
        assert now_response.result(timeout=5).json() == {"unchanged": True}


def test_route_aggregates_recon_counts_across_projects(tmp_path: Path) -> None:
    projects = []
    for name in ("one", "two"):
        path = tmp_path / name
        repo(path)
        write_json(path / ".snodo" / "recons" / "live" / "state.json", {
            "status": "running", "created_at": 970,
        })
        projects.append(SimpleNamespace(name=name, path=path))

    result = build_now(projects, 1000)

    assert result["counters"]["recons"] == {"count": 2, "running": 2, "completed": 0}


def test_superseded_outside_row_is_flagged_and_excluded_from_failed_counter(tmp_path: Path) -> None:
    path = tmp_path / "project"
    repo(path)
    seed_job(path, "queue-old", "queue-old", 800, status="failed", created_at=800,
             queues="default", job_type="queue")
    seed_job(path, "queue-new", "queue-new", 900, status="completed", created_at=900,
             queues="default", job_type="queue")

    result = build_now([SimpleNamespace(name="project", path=path)], 1000)

    project = result["projects"][0]
    rows = {row["job"]["job_id"]: row for row in project["outside_plan"]}
    assert rows["queue-old"]["superseded"] is True
    assert rows["queue-old"]["status"] == "failed"
    assert "superseded" not in rows["queue-new"]
    assert result["counters"]["tasks"]["by_status"] == {"completed": 1}
    assert result["counters"]["tasks"]["superseded"] == 1


def test_plan_task_rows_unchanged_when_jobs_are_superseded(tmp_path: Path) -> None:
    path = tmp_path / "project"
    repo(path)
    seed_plan(path, "build", {"task-1": "failed"}, [{"id": "one", "tasks": ["task-1"]}])
    seed_job(path, "old-failed", "task-1", 800, status="failed", created_at=800,
             task_plan="build")
    seed_job(path, "new-done", "task-1", 900, status="completed", created_at=900,
             task_plan="build")

    result = build_now([SimpleNamespace(name="project", path=path)], 1000)

    task = result["projects"][0]["plans"][0]["wave_groups"][0]["tasks"][0]
    assert task["status"] == "failed"
    assert "superseded" not in task


def test_project_without_jobs_keeps_unchanged_payload(tmp_path: Path) -> None:
    path = tmp_path / "quiet"
    repo(path)
    (path / ".snodo").mkdir()

    result = build_now([SimpleNamespace(name="quiet", path=path)], 1000)

    assert result["projects"][0] == {
        "name": "quiet", "liveness": "no_recent_signal", "last_activity_at": None,
        "plans": [], "outside_plan": [], "reviews": [],
    }
    assert result["counters"]["tasks"] == {"count": 0, "by_status": {}}


def test_supersession_rule_failure_leaves_rows_unflagged_and_route_answers(
    tmp_path: Path, monkeypatch
) -> None:
    path = tmp_path / "project"
    repo(path)
    seed_job(path, "queue-old", "queue-old", 800, status="failed", created_at=800,
             queues="default", job_type="queue")
    seed_job(path, "queue-new", "queue-new", 900, status="completed", created_at=900,
             queues="default", job_type="queue")

    def fail(_jobs):
        raise RuntimeError("rule unavailable")

    monkeypatch.setattr("snodo.web.now_tree.superseded_job_ids", fail)
    result = build_now([SimpleNamespace(name="project", path=path)], 1000)

    project = result["projects"][0]
    rows = {row["job"]["job_id"]: row for row in project["outside_plan"]}
    assert "superseded" not in rows["queue-old"]
    assert result["window_hours"] == 24
def test_project_query_returns_only_the_chosen_project(tmp_path: Path) -> None:
    from snodo.web.app import create_app
    from snodo.web.projects import Project

    alpha = tmp_path / "alpha"
    repo(alpha)
    seed_plan(alpha, "alpha-plan", {"task-1": "in_progress"}, [{"id": "one", "tasks": ["task-1"]}])
    seed_job(alpha, "job-alpha", "task-1", 900)
    beta = tmp_path / "beta"
    repo(beta)
    seed_plan(beta, "beta-plan", {"task-2": "in_progress"}, [{"id": "one", "tasks": ["task-2"]}])
    seed_job(beta, "job-beta", "task-2", 900)

    app = create_app([Project("alpha", alpha), Project("beta", beta)])
    client = TestClient(app, base_url="http://localhost")

    chosen = client.get("/api/now", params={"project": "alpha"})
    assert chosen.status_code == 200
    assert [row["name"] for row in chosen.json()["projects"]] == ["alpha"]

    everything = client.get("/api/now")
    assert everything.status_code == 200
    assert {row["name"] for row in everything.json()["projects"]} == {"alpha", "beta"}

    unknown = client.get("/api/now", params={"project": "missing"})
    assert unknown.status_code == 404
    assert unknown.json()["error"]


def test_project_query_does_not_read_the_other_folder(tmp_path: Path, monkeypatch) -> None:
    from snodo.web import routes_now
    from snodo.web.app import create_app
    from snodo.web.projects import Project

    alpha = tmp_path / "alpha"
    repo(alpha)
    (alpha / ".snodo").mkdir()
    beta = tmp_path / "beta"
    repo(beta)
    (beta / ".snodo").mkdir()

    seen: list[str] = []
    real_data = routes_now._project_data
    real_requests = routes_now._project_requests

    def data(project, now):
        seen.append(project.name)
        return real_data(project, now)

    def requests(project, now):
        seen.append(project.name)
        return real_requests(project, now)

    monkeypatch.setattr(routes_now, "_project_data", data)
    monkeypatch.setattr(routes_now, "_project_requests", requests)
    app = create_app([Project("alpha", alpha), Project("beta", beta)])

    response = TestClient(app, base_url="http://localhost").get(
        "/api/now", params={"project": "alpha"}
    )

    assert response.status_code == 200
    assert seen
    assert set(seen) == {"alpha"}
