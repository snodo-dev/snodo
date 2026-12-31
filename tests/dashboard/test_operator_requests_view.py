"""Terminal dashboard view of open requests from an orchestrator (ADR 083)."""

import asyncio
import json
from datetime import UTC, datetime

from textual.app import App, ComposeResult
from textual.containers import Vertical

from snodo.dashboard.snapshot import build_snapshot
from snodo.dashboard.snapshot_runs import build_run_snapshot
from snodo.dashboard.snapshot_tiles import header_state
from snodo.dashboard.widgets.outcomes import WaitingStrip
from snodo.infrastructure.operator_requests import add_request
from snodo.infrastructure.session import SessionManager


class _StripHost(App):
    def compose(self) -> ComposeResult:
        with Vertical():
            yield WaitingStrip(id="waiting")


def _setup(tmp_path, monkeypatch):
    project = tmp_path / "project"
    snodo_dir = project / ".snodo"
    snodo_dir.mkdir(parents=True)
    (snodo_dir / "project.json").write_text(json.dumps({
        "id": "github.com/test/operator-requests",
        "project.id": "github.com/test/operator-requests",
        "scope": "remote",
    }))
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    manager = SessionManager()
    session = manager.create_session("producer", str(project))
    return project, manager, session


def _strip_plain(waiting):
    async def run():
        app = _StripHost()
        async with app.run_test() as pilot:
            await pilot.pause()
            strip = app.query_one("#waiting", WaitingStrip)
            strip.update(waiting)
            return strip.render().plain
    return asyncio.run(run())


def test_an_open_request_counts_for_waiting_on_you_in_the_header(tmp_path, monkeypatch):
    project, manager, session = _setup(tmp_path, monkeypatch)
    moment = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    add_request(manager, session, "Please cut the release", "orchestrator", now=moment)

    state = header_state({
        "project_root": str(project),
        "now": moment.timestamp() + 30,
        "runs_all": [],
        "attention": {"awaiting": []},
    })
    assert state["label"] == "Waiting on you"
    assert "1 request(s)" in state["detail"]

    snapshot = build_snapshot(project)
    assert snapshot["header"]["label"] == "Waiting on you"
    assert snapshot["waiting"][0]["kind"] == "request"
    assert snapshot["waiting"][0]["text"] == "Please cut the release"


def test_strip_shows_request_before_tickets_with_asker_text_time_and_command(
    tmp_path, monkeypatch,
):
    project, manager, session = _setup(tmp_path, monkeypatch)
    asked = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    now = asked.timestamp() + 65
    add_request(
        manager,
        session,
        "Please cut the release",
        "orchestrator",
        command="snodo run --plan release",
        now=asked,
    )
    result = build_run_snapshot({
        "project_root": str(project),
        "now": now,
        "attention": {"awaiting": [{
            "task_ref": "task-1",
            "label": "Needs you",
            "waited_seconds": 10,
        }]},
    }, [], [], {}, now)
    waiting = result["waiting"]
    assert [row.get("kind") for row in waiting] == ["request", None]
    assert waiting[0]["asked_by"] == "orchestrator"
    assert waiting[0]["command"] == "snodo run --plan release"
    assert waiting[0]["waited_seconds"] == 65.0

    plain = _strip_plain(waiting)
    request_text = plain.index("Please cut the release")
    assert plain.index("Needs you") < plain.index("orchestrator") < request_text
    assert plain.index("orchestrator") < plain.index("Please cut the release") < plain.index("1m05s")
    assert "snodo run --plan release" in plain
    assert request_text < plain.index("task-1")


def test_long_request_text_is_cut_and_marks_the_cut(tmp_path, monkeypatch):
    project, manager, session = _setup(tmp_path, monkeypatch)
    asked = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    now = asked.timestamp() + 120
    long_text = ("Please check the release checklist before you continue " * 4).strip()
    assert len(long_text) > 80
    add_request(manager, session, long_text, "orchestrator", now=asked)

    result = build_run_snapshot({
        "project_root": str(project), "now": now,
    }, [], [], {}, now)
    plain = _strip_plain(result["waiting"])
    assert long_text not in plain
    assert long_text[:79] + "…" in plain


def test_colour_markup_in_request_text_is_shown_as_written(tmp_path, monkeypatch):
    project, manager, session = _setup(tmp_path, monkeypatch)
    moment = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    text = "[red]Please[/red] [bold]cut[/bold] [link=x]the release[/link]"
    add_request(manager, session, text, "orchestrator", now=moment)
    snapshot = build_snapshot(project)
    plain = _strip_plain(snapshot["waiting"])
    assert text in plain


def test_unreadable_requests_leave_everything_else_as_before(
    tmp_path, monkeypatch,
):
    project, manager, session = _setup(tmp_path, monkeypatch)
    moment = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    now = moment.timestamp() + 90
    add_request(manager, session, "Not shown when unreadable", "orchestrator", now=moment)

    import snodo.infrastructure.operator_requests as store
    def fail(*args, **kwargs):
        raise OSError("sessions unreadable")
    monkeypatch.setattr(store, "open_requests", fail)

    liveness = {
        "project_root": str(project),
        "now": now,
        "runs_all": [{
            "kind": "task", "run_id": "done", "status": "completed",
            "started_at": now - 10, "completed_at": now - 5,
        }],
        "attention": {"awaiting": [{
            "task_ref": "task-1", "label": "Needs you", "waited_seconds": 90,
        }]},
    }
    state = header_state(liveness)
    assert state["label"] == "Waiting on you"
    assert "1 task(s)" in state["detail"]

    result = build_run_snapshot(liveness, [], [], {}, now)
    assert result["waiting"] == [{
        "task_id": "task-1", "label": "Needs you", "waited_seconds": 90.0,
    }]
    assert result["outcomes"][0]["task_id"] == "done"
    plain = _strip_plain(result["waiting"])
    assert "task-1 Needs you" in plain
    assert "Not shown when unreadable" not in plain
