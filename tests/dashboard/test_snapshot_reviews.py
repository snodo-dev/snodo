"""Tests for review rows in the dashboard's recon table."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import json
import os

import pytest

from snodo.dashboard.now_app import NowApp
from snodo.dashboard.recon_detail import ReconDetailScreen
from snodo.dashboard.snapshot_recons import build_recon_rows
from snodo.dashboard.widgets.recons import ReconsTable
from snodo.infrastructure import review_runs

NOW = 1_700_000_000.0


@pytest.fixture
def home(tmp_path, monkeypatch):
    directory = tmp_path / "snodo-home"
    monkeypatch.setattr(review_runs, "resolve_home", lambda: directory)
    return directory


@pytest.fixture
def repo(tmp_path):
    directory = tmp_path / "repository"
    directory.mkdir()
    return directory


def _stamp(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, UTC)


def _recon(root, name, *, status="complete", created=NOW - 200, completed=NOW - 100):
    directory = root / ".snodo" / "recons" / name
    directory.mkdir(parents=True)
    (directory / "state.json").write_text(json.dumps({
        "recon_id": name, "query": "Question", "status": status,
        "created_at": created, "completed_at": completed,
        "agents": ["a", "b"],
    }), encoding="utf-8")


def _start(repo, *, at, base=None, head=None, pull_request=None,
           models=("model-a",), pid=None):
    kwargs = {"now": _stamp(at), "models": list(models)}
    if base is not None:
        kwargs["base"] = base
    if head is not None:
        kwargs["head"] = head
    if pull_request is not None:
        kwargs["pull_request"] = pull_request
    if pid is not None:
        kwargs["pid"] = pid
    return review_runs.start_review_run(repo, **kwargs)


def _finish(review_id, *, at, status="complete", findings=0, models=None):
    return review_runs.finish_review_run(
        review_id,
        status=status,
        findings=findings,
        models=models or [{"model": "model-a", "answered": True}],
        now=_stamp(at),
    )


def test_running_and_recent_reviews_join_recons_and_old_finished_are_skipped(home, repo):
    _recon(repo, "recon-running", status="running", created=NOW - 10, completed=None)
    _recon(repo, "recon-finished", status="complete", created=NOW - 200, completed=NOW - 100)
    running = _start(repo, at=NOW - 20, base="a" * 40, head="b" * 40,
                     models=("model-a", "model-b"))
    recent = _start(repo, at=NOW - 300, base="c" * 40, head="d" * 40)
    _finish(recent["id"], at=NOW - 50, findings=2)
    old = _start(repo, at=NOW - 200_000, base="e" * 40, head="f" * 40)
    _finish(old["id"], at=NOW - 90_000, findings=5)

    rows = build_recon_rows(repo, now=NOW)

    assert [row["id"] for row in rows] == [
        "recon-running", running["id"], recent["id"], "recon-finished",
    ]
    assert old["id"] not in {row["id"] for row in rows}
    assert rows[1]["status"] == "running"
    assert rows[2]["status"] == "complete"


def test_finished_recons_and_reviews_share_the_same_cap(home, repo):
    for index in range(6):
        _recon(repo, f"recon-{index}", completed=NOW - 100 + index)
    for index in range(6):
        review = _start(repo, at=NOW - 200 + index, base="a" * 40, head="b" * 40)
        _finish(review["id"], at=NOW - 50 + index)
    extra_running = _start(repo, at=NOW, base="a" * 40, head="c" * 40)

    rows = build_recon_rows(repo, now=NOW)

    assert len(rows) == 11
    assert rows[0]["id"] == extra_running["id"]
    assert rows[0]["status"] == "running"
    finished_ids = [row["id"] for row in rows[1:]]
    assert len(finished_ids) == 10
    assert "recon-0" not in finished_ids
    assert "recon-1" not in finished_ids
    assert any(review_id.startswith("review_") for review_id in finished_ids)


def test_review_query_shows_comparison_and_findings_at_the_end(home, repo):
    commits = _start(repo, at=NOW - 100, base="a" * 40, head="b" * 40)
    _finish(commits["id"], at=NOW - 60, findings=4)
    pull = _start(repo, at=NOW - 90, pull_request=2642)
    _finish(pull["id"], at=NOW - 50, findings=1)

    rows = {row["id"]: row for row in build_recon_rows(repo, now=NOW)}

    assert rows[commits["id"]]["query"] == "Review aaaaaaa..bbbbbbb · 4 findings"
    assert rows[pull["id"]]["query"] == "Review #2642 · 1 finding"
    assert rows[commits["id"]]["query"].endswith("4 findings")
    assert rows[pull["id"]]["query"].endswith("1 finding")


def test_review_agents_count_models_that_answered(home, repo):
    running = _start(
        repo, at=NOW - 30, base="a" * 40, head="b" * 40,
        models=("model-a", "model-b", "model-c"),
    )
    review_runs.update_review_run(running["id"], models=[
        {"model": "model-a", "steps": 2, "answered": True},
        {"model": "model-b", "steps": 1, "answered": True},
        {"model": "model-c", "steps": 1, "answered": False},
    ])

    row = next(row for row in build_recon_rows(repo, now=NOW) if row["id"] == running["id"])

    assert row["agent_count"] == 3
    assert row["agents_done"] == 2


def test_dead_running_review_is_not_shown_as_running(home, repo, monkeypatch):
    alive = _start(repo, at=NOW - 20, base="a" * 40, head="b" * 40, pid=os.getpid())
    dead = _start(repo, at=NOW - 10, base="c" * 40, head="d" * 40, pid=424242)
    monkeypatch.setattr(review_runs, "pid_alive", lambda pid: pid != 424242)

    rows = build_recon_rows(repo, now=NOW)

    ids = {row["id"]: row for row in rows}
    assert ids[alive["id"]]["status"] == "running"
    assert dead["id"] not in ids
    assert all(not (row["id"] == dead["id"] and row["status"] == "running") for row in rows)


def test_selecting_a_review_does_not_open_an_empty_detail_screen(home, repo, monkeypatch):
    monkeypatch.setattr(NowApp, "_request_snapshot", lambda self: None)
    snapshot = {
        "project": "demo", "generated_at": "2026-12-07T12:00:00+00:00",
        "header": {}, "tiles": {}, "in_flight": [], "waiting": [], "outcomes": [],
        "plans": [], "history": {"delivery": {}, "gates": {}},
        "recons": [{
            "id": "review_abc123def456", "query": "Review aaaaaaa..bbbbbbb · 2 findings",
            "status": "complete", "agent_count": 2, "agents_done": 2,
            "age_seconds": 30,
        }],
    }

    async def run():
        app = NowApp(str(repo))
        async with app.run_test() as pilot:
            await pilot.pause()
            app._snapshot_ready(snapshot)
            table = app.query_one("#now-recons", ReconsTable)
            table.move_cursor(row=0, animate=False)
            await pilot.press("c", "o")
            await pilot.pause()
            assert app.screen is app.screen_stack[0]
            assert not isinstance(app.screen, ReconDetailScreen)

    asyncio.run(run())
