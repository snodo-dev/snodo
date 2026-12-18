"""Pilot tests for the Now-first dashboard shell."""

import asyncio
from pathlib import Path
import threading
from unittest.mock import patch

from textual.widgets import TabbedContent

import pytest

from snodo.dashboard.now_app import NowApp


@pytest.fixture(autouse=True)
def _no_background_snapshot(monkeypatch):
    """Keep the app's own refresh thread from replacing the snapshots a test injects.

    NowApp requests a real snapshot on mount and every two seconds. On a busy machine
    that thread can finish after a test has injected its own snapshot and overwrite it.
    """
    monkeypatch.setattr(NowApp, "_request_snapshot", lambda self: None)


def _snapshot(name="plan-1"):
    return {
        "project": "demo", "generated_at": "2026-12-07T12:00:00+00:00",
        "header": {"label": "Idle", "detail": "No tasks are running"},
        "tiles": {}, "in_flight": [], "waiting": [], "outcomes": [],
        "plans": [{"name": name, "tasks": {"a": "completed"}}],
        "history": {"delivery": {}, "gates": {}},
    }


def test_now_app_mounts_and_switches_tabs(tmp_path):
    async def run():
        with patch("snodo.dashboard.now_app.build_snapshot", return_value=_snapshot()):
            app = NowApp(str(tmp_path))
            async with app.run_test() as pilot:
                await pilot.pause()
                tabs = app.query_one("#dashboard-tabs", TabbedContent)
                assert tabs.active == "now"
                for key, tab in (("2", "plans"), ("3", "delivery"), ("4", "gate"), ("5", "stats"), ("1", "now")):
                    await pilot.press(key)
                    await pilot.pause()
                    assert tabs.active == tab
    asyncio.run(run())


def test_enter_expands_plan_without_manual_focus(tmp_path):
    from snodo.dashboard.widgets.summary import PlansTable

    async def run():
        plan = {"name": "release", "waves": [{"id": "1", "tasks": ["task-a"]}], "tasks": {"task-a": "pending"}}
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            app._snapshot_ready({**_snapshot(), "plans": [plan]})
            await pilot.press("2")
            await pilot.pause()
            table = app.query_one("#plans-table", PlansTable)
            assert table.has_focus
            await pilot.press("enter")
            await pilot.pause()
            assert table.row_count > 1

    asyncio.run(run())


def test_plans_tab_focuses_table_without_manual_focus(tmp_path):
    from snodo.dashboard.widgets.summary import PlansTable

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("2")
            await pilot.pause()
            table = app.query_one("#plans-table", PlansTable)
            assert table.has_focus
            tabs = app.query_one("#dashboard-tabs", TabbedContent)
            tabs.active = "now"
            await pilot.pause()
            await pilot.click("#--content-tab-plans")
            await pilot.pause()
            assert table.has_focus

    asyncio.run(run())


def test_refresh_while_plan_overlay_open_keeps_overlay(tmp_path):
    from snodo.dashboard.plan_intent import PlanIntentScreen

    async def run():
        plan = {"name": "release", "waves": [{"id": "1", "tasks": ["task-a"]}], "tasks": {"task-a": "pending"}}
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            app._snapshot_ready({**_snapshot(), "plans": [plan]})
            await pilot.press("2", "o")
            await pilot.pause()
            overlay = app.screen
            assert isinstance(overlay, PlanIntentScreen)
            app._snapshot_ready({**_snapshot(), "plans": [plan]})
            await pilot.pause()
            assert app.screen is overlay

    asyncio.run(run())


def test_freeze_keeps_new_snapshot_until_unfrozen(tmp_path):
    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            app._snapshot_ready(_snapshot("plan-1"))
            await pilot.press("space")
            await pilot.pause()
            app._snapshot_ready(_snapshot("plan-2"))
            assert app.query_one("#plans-table").get_row_at(0)[0] == "plan-1"
            await pilot.press("space")
            await pilot.pause()
            assert app.query_one("#plans-table").get_row_at(0)[0] == "plan-2"
    asyncio.run(run())


def test_refresh_failure_and_quit(tmp_path):
    async def run():
        with patch("snodo.dashboard.now_app.build_snapshot", return_value=_snapshot("plan-1")):
            app = NowApp(str(tmp_path))
            async with app.run_test() as pilot:
                await pilot.pause()
                app._snapshot_ready(_snapshot("plan-1"))
                app._snapshot_failed(RuntimeError("offline"))
                assert app.query_one("#plans-table").get_row_at(0)[0] == "plan-1"
                await pilot.press("q")
                await pilot.pause()
                assert not app.is_running
    asyncio.run(run())


def _flight_snapshot():
    snapshot = _snapshot()
    snapshot["in_flight"] = [{
        "name": "plan-a", "tasks": [{
            "id": "task-1", "status": "running", "wave": 2,
            "phase": "coding", "elapsed_seconds": 12,
            "validators": [{"validator_id": "review"}],
        }],
    }]
    return snapshot


def test_open_task_with_o_and_enter_and_escape_restores_row(tmp_path):
    from snodo.dashboard.task_detail import TaskDetailScreen
    from snodo.dashboard.widgets.flight import FlightTree

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            app._snapshot_ready(_flight_snapshot())
            tree = app.query_one("#now-flight", FlightTree)
            tree.move_cursor(row=1, animate=False)
            tree.focus()
            selected = tree._row_locations.get_key(tree.cursor_row)
            await pilot.press("o")
            await pilot.pause()
            screen = app.screen
            assert isinstance(screen, TaskDetailScreen)
            assert (screen.plan, screen.task_id) == ("plan-a", "task-1")
            header = screen.query_one("#task-detail-header").render().plain
            assert "Task: plan-a:task-1  ·  Status: running" in header
            assert "Wave: 2  ·  Phase: coding  ·  Elapsed: 0:12" in header
            await pilot.press("escape")
            await pilot.pause()
            assert app.screen is app.screen_stack[0]
            assert tree._row_locations.get_key(tree.cursor_row) == selected
            await pilot.press("enter")
            await pilot.pause()
            assert isinstance(app.screen, TaskDetailScreen)
            assert (app.screen.plan, app.screen.task_id) == ("plan-a", "task-1")
    asyncio.run(run())


def test_open_outcome_task_and_escape_restores_selected_row(tmp_path):
    from snodo.dashboard.task_detail import TaskDetailScreen
    from snodo.dashboard.widgets.outcomes import OutcomesTable

    async def run():
        app = NowApp(str(tmp_path))
        outcomes = [
            {"task_id": "task-planned", "time": 1, "outcome": "completed", "validator": "guard", "duration_seconds": 12, "cost": 0.2},
            {"task_id": "task_0a379c16412d_fresh_j_2f9cca213d84_fresh_j_0d119773b3bf", "time": 2, "outcome": "failed"},
        ]
        async with app.run_test() as pilot:
            await pilot.pause()
            app._snapshot_ready({**_snapshot(), "outcomes": outcomes})
            table = app.query_one("#now-outcomes", OutcomesTable)
            for row, task_id, status, validator, elapsed in (
                (0, "task-planned", "completed", "guard", "12s"),
                (1, "task_0a379c16412d_fresh_j_2f9cca213d84_fresh_j_0d119773b3bf", "failed", "—", "—"),
            ):
                table.move_cursor(row=row, animate=False)
                table.focus()
                selected = table._row_locations.get_key(table.cursor_row)
                await pilot.press("o")
                await pilot.pause()
                assert isinstance(app.screen, TaskDetailScreen)
                assert app.screen.plan == ""
                assert app.screen.task_id == task_id
                assert (app.screen.status, app.screen.validator_summary, app.screen.elapsed) == (status, validator, elapsed)
                await pilot.press("escape")
                await pilot.pause()
                assert app.screen is app.screen_stack[0]
                assert table.has_focus
                assert table._row_locations.get_key(table.cursor_row) == selected

    asyncio.run(run())


def test_open_non_task_hints_and_other_tab_ignores_o(tmp_path):
    from textual.widgets import Static
    from snodo.dashboard.widgets.flight import FlightTree

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            app._snapshot_ready(_flight_snapshot())
            tree = app.query_one("#now-flight", FlightTree)
            tree.move_cursor(row=0, animate=False)
            tree.focus()
            await pilot.press("o")
            await pilot.pause()
            assert "Select a task or recon row, then press o" in app.query_one("#dashboard-status", Static).render().plain
            assert app.screen is app.screen_stack[0]
            await pilot.press("3")
            await pilot.press("o")
            await pilot.pause()
            assert app.screen is app.screen_stack[0]
    asyncio.run(run())


def test_refresh_keeps_task_detail_open(tmp_path):
    from snodo.dashboard.task_detail import TaskDetailScreen
    from snodo.dashboard.widgets.flight import FlightTree

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            app._snapshot_ready(_flight_snapshot())
            tree = app.query_one("#now-flight", FlightTree)
            tree.move_cursor(row=1, animate=False)
            await pilot.press("o")
            await pilot.pause()
            detail = app.screen
            changed = _flight_snapshot()
            changed["in_flight"] = []
            app._snapshot_ready(changed)
            await pilot.pause()
            assert app.screen is detail
            assert isinstance(app.screen, TaskDetailScreen)
            assert (detail.plan, detail.task_id) == ("plan-a", "task-1")
    asyncio.run(run())


def test_delivery_window_cycles_only_on_delivery_tab(tmp_path):
    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("w")
            assert app._delivery_days == 7
            for expected in (30, 90, 7):
                await pilot.press("3")
                await pilot.press("w")
                await pilot.pause()
                assert app._delivery_days == expected
                await pilot.press("1")
    asyncio.run(run())


def test_open_plan_intent_from_plan_and_task_rows_restores_cursor(tmp_path):
    from snodo.dashboard.plan_intent import PlanIntentScreen
    from snodo.dashboard.widgets.summary import PlansTable

    async def run():
        plan = {
            "name": "release", "intent": "Ship the release safely.",
            "waves": [{"id": "1", "tasks": ["task-a"]}],
            "tasks": {"task-a": "pending"}, "delivery": "no_branch",
        }
        with patch("snodo.dashboard.now_app.build_snapshot", return_value={**_snapshot(), "plans": [plan]}):
            app = NowApp(str(tmp_path))
            async with app.run_test() as pilot:
                await pilot.pause()
                app._snapshot_ready({**_snapshot(), "plans": [plan]})
                await pilot.press("2")
                table = app.query_one("#plans-table", PlansTable)
                table.focus()
                table.move_cursor(row=0, animate=False)
                selected = table.selected_key()
                await pilot.press("o")
                await pilot.pause()
                assert isinstance(app.screen, PlanIntentScreen)
                assert app.screen.plan is plan
                await pilot.press("escape")
                await pilot.pause()
                assert table.selected_key() == selected
                await pilot.press("enter")
                await pilot.pause()
                table.move_cursor(row=2, animate=False)
                selected = table.selected_key()
                await pilot.press("o")
                await pilot.pause()
                assert isinstance(app.screen, PlanIntentScreen)
                assert app.screen.plan is plan
                await pilot.press("escape")
                await pilot.pause()
                assert table.selected_key() == selected

    asyncio.run(run())


def test_open_plan_without_selection_shows_hint(tmp_path):
    from textual.widgets import Static

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            app._snapshot_ready({**_snapshot(), "plans": []})
            await pilot.press("2", "o")
            await pilot.pause()
            assert "Select a plan row, then press o" in app.query_one("#dashboard-status", Static).render().plain

    asyncio.run(run())


def test_stats_window_cycles_only_on_stats_tab(tmp_path):
    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("w")
            assert app._stats_days == 7
            for expected in (30, 90, 7):
                await pilot.press("5", "w")
                await pilot.pause()
                assert app._stats_days == expected
                await pilot.press("1")
    asyncio.run(run())


def test_open_recon_from_recons_table(tmp_path):
    from snodo.dashboard.recon_detail import ReconDetailScreen
    from snodo.dashboard.widgets.recons import ReconsTable

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            app._snapshot_ready({**_snapshot(), "recons": [{
                "id": "recon-a", "status": "complete", "agent_count": 1, "agents_done": 1,
                "age": "1m", "summary": "A question",
            }]})
            table = app.query_one("#now-recons", ReconsTable)
            table.move_cursor(row=0, animate=False)
            await pilot.press("c", "o")
            await pilot.pause()
            assert isinstance(app.screen, ReconDetailScreen)
            assert app.screen.recon_id == "recon-a"
            await pilot.press("escape")
            await pilot.pause()
            assert table.has_focus

    asyncio.run(run())


def test_recons_binding_toggles_focus_and_reports_empty(tmp_path):
    from textual.widgets import Static
    from snodo.dashboard.widgets.recons import ReconsTable

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            app._snapshot_ready({**_snapshot(), "recons": [{
                "id": "recon-a", "status": "complete", "agent_count": 1, "agents_done": 1,
                "age": "1m", "summary": "A question",
            }]})
            table = app.query_one("#now-recons", ReconsTable)
            await pilot.press("c")
            await pilot.pause()
            assert table.has_focus
            await pilot.press("c")
            await pilot.pause()
            assert app.query_one("#now-flight").has_focus
            app._snapshot_ready({**_snapshot(), "recons": []})
            await pilot.press("c")
            await pilot.pause()
            assert app.query_one("#dashboard-status", Static).render().plain == "No recons to show"

    asyncio.run(run())


def test_recons_binding_does_nothing_off_now_tab(tmp_path):
    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("2", "c")
            await pilot.pause()
            assert app.query_one("#dashboard-tabs", TabbedContent).active == "plans"

    asyncio.run(run())


def test_gate_tab_focuses_table_and_a_toggles_all_rows(tmp_path):
    async def run():
        records = [
            {"time": "2026-12-09T10:00:00Z", "task_id": "open", "plan": "p", "resolution": "needs_action"},
            {"time": "2026-12-09T09:00:00Z", "task_id": "done", "plan": "p", "resolution": "obsolete"},
        ]
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            app._snapshot_ready({**_snapshot(), "history": {"gates": {"records": records}}})
            await pilot.press("4")
            await pilot.pause()
            table = app.query_one("#gate-table")
            assert table.has_focus
            assert table.row_count == 1
            await pilot.press("a")
            await pilot.pause()
            assert table.row_count == 2
            await pilot.press("a")
            await pilot.pause()
            assert table.row_count == 1
    asyncio.run(run())


def test_gate_detail_open_and_escape_restores_selected_row(tmp_path):
    from snodo.dashboard.gate_detail import GateDetailScreen

    async def run():
        records = [
            {"time": "2026-12-09T10:00:00Z", "task_id": "open", "plan": "p", "resolution": "needs_action"},
            {"time": "2026-12-09T09:00:00Z", "task_id": "other", "plan": "q", "resolution": "needs_action"},
        ]
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            app._snapshot_ready({**_snapshot(), "history": {"gates": {"records": records}}})
            await pilot.press("4")
            table = app.query_one("#gate-table")
            table.move_cursor(row=1, animate=False)
            selected = app.query_one("#history-view").selected_key()
            await pilot.press("enter")
            await pilot.pause()
            assert isinstance(app.screen, GateDetailScreen)
            await pilot.press("escape")
            await pilot.pause()
            assert table.has_focus
            assert app.query_one("#history-view").selected_key() == selected
    asyncio.run(run())


def test_gate_detail_opens_planless_chained_task_with_o_and_enter(tmp_path):
    from snodo.dashboard.gate_detail import GateDetailScreen

    async def run(key):
        task_id = "task_0a379c16412d_fresh_j_2f9cca213d84"
        records = [{"task_id": task_id, "resolution": "needs_action"}]
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            app._snapshot_ready({**_snapshot(), "history": {"gates": {"records": records}}})
            await pilot.press("4")
            table = app.query_one("#gate-table")
            selected = app.query_one("#history-view").selected_key()
            await pilot.press(key)
            await pilot.pause()
            assert isinstance(app.screen, GateDetailScreen)
            await pilot.press("escape")
            await pilot.pause()
            assert table.has_focus
            assert app.query_one("#history-view").selected_key() == selected

    async def both():
        await run("o")
        await run("enter")

    asyncio.run(both())


def test_gate_open_does_nothing_while_overlay_is_open(tmp_path):
    from snodo.dashboard.plan_intent import PlanIntentScreen

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("2")
            app.push_screen(PlanIntentScreen({"name": "overlay"}))
            await pilot.pause()
            overlay = app.screen
            await pilot.press("4", "o")
            await pilot.pause()
            assert app.screen is overlay
    asyncio.run(run())


def test_jump_to_job_id_and_return_to_dashboard(tmp_path, monkeypatch):
    from snodo.dashboard.task_detail import TaskDetailScreen
    from snodo.dashboard.jump_screen import JumpScreen

    async def run():
        job_id = "j_02c0c58e2ad2"
        state = tmp_path / ".snodo" / "jobs" / job_id / "state.json"
        state.parent.mkdir(parents=True)
        state.write_text("{}", encoding="utf-8")
        monkeypatch.setattr(TaskDetailScreen, "_follow", lambda self, job_id: None)
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("s")
            assert isinstance(app.screen, JumpScreen)
            await pilot.press(*list("  " + job_id + "  "), "enter")
            await pilot.pause()
            assert isinstance(app.screen, TaskDetailScreen)
            assert app.screen.job_id == job_id
            await pilot.press("escape")
            await pilot.pause()
            assert app.screen is app.screen_stack[0]
    asyncio.run(run())


def test_jump_invalid_id_keeps_prompt_open_and_escape_closes(tmp_path):
    from snodo.dashboard.jump_screen import JumpScreen
    from textual.widgets import Static

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("s")
            await pilot.press(*list("not-a-job-id"), "enter")
            await pilot.pause()
            assert isinstance(app.screen, JumpScreen)
            assert "Enter a valid job id" in app.screen.query_one("#jump-error", Static).render().plain
            await pilot.press("escape")
            await pilot.pause()
            assert app.screen is app.screen_stack[0]
    asyncio.run(run())


def test_jump_unknown_job_opens_detail_with_missing_record_message(tmp_path, monkeypatch):
    from snodo.dashboard.task_detail import TaskDetailScreen
    from textual.widgets import RichLog

    async def run():
        monkeypatch.setattr(TaskDetailScreen, "_follow", lambda self, job_id: None)
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("s")
            await pilot.press(*list("j_000000000000"), "enter")
            await pilot.pause()
            assert isinstance(app.screen, TaskDetailScreen)
            assert app.screen.job_id == "j_000000000000"
            assert "No record found" in " ".join(str(line) for line in app.screen.query_one(RichLog).lines)
            await pilot.press("escape")
    asyncio.run(run())


def test_jump_to_recon_id(tmp_path, monkeypatch):
    from snodo.dashboard.recon_detail import ReconDetailScreen

    async def run():
        recon_id = "rec_629b40"
        state = tmp_path / ".snodo" / "recons" / recon_id / "state.json"
        state.parent.mkdir(parents=True)
        state.write_text('{"status": "complete"}', encoding="utf-8")
        monkeypatch.setattr(ReconDetailScreen, "_follow", lambda self, recon_id: None)
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("s")
            await pilot.press(*list(recon_id), "enter")
            await pilot.pause()
            assert isinstance(app.screen, ReconDetailScreen)
            assert app.screen.recon_id == recon_id
    asyncio.run(run())


def test_project_switcher_keeps_single_project_unchanged(tmp_path):
    from textual.widgets import Static

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.query_one("#project-name", Static).render().plain.strip() == tmp_path.name
            root = app.project_root
            await pilot.press("p")
            await pilot.pause()
            assert app.project_root == root
            assert app.query_one("#project-name", Static).render().plain.strip() == tmp_path.name
    asyncio.run(run())


def test_project_switcher_cycles_and_discards_stale_snapshot(tmp_path):
    from textual.widgets import Static

    roots = [tmp_path / name for name in ("alpha", "beta", "gamma")]

    async def run():
        app = NowApp(project_roots=[str(root) for root in roots])
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.query_one("#project-name", Static).render().plain.strip() == "alpha (1/3)"
            old_request = app._snapshot_request_id
            await pilot.press("p")
            await pilot.pause()
            assert app.project_root == str(roots[1])
            assert app.query_one("#project-name", Static).render().plain.strip() == "beta (2/3)"
            app._snapshot_ready(old_request, _snapshot("stale"))
            assert app.snapshot == {}
            await pilot.press("p")
            await pilot.press("p")
            await pilot.pause()
            assert app.project_root == str(roots[0])
            assert app.query_one("#project-name", Static).render().plain.strip() == "alpha (1/3)"
    asyncio.run(run())

async def _wait_for_dashboard(pilot, predicate, timeout=2.0):
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        await pilot.pause(0.01)
        if predicate():
            return
    assert predicate()


def _config_projection(selector="jev"):
    return {
        "available": True,
        "model_selection": {
            "configured": True,
            "selector": selector,
            "objective": "cost",
            "applied_to": ["coder", "validators"],
            "scorer": "shadow",
        },
        "llm": {
            "coder": {
                "max_tool_turns": 12,
                "timeout_seconds": 900,
                "silence_timeout_seconds": 120,
            },
            "validator": {"max_tool_turns": 3},
        },
    }


def test_config_tab_exists_and_key_six_selects_it(tmp_path, monkeypatch):
    from textual.widgets import Static, TabPane
    from snodo.dashboard.widgets.config_view import ConfigView

    monkeypatch.setattr("snodo.dashboard.now_app.get_config_view", lambda: {"available": False})

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            pane = app.query_one("#config", TabPane)
            assert pane.id == "config"
            assert app.query_one("#config-view", ConfigView)
            tabs = app.query_one("#dashboard-tabs", TabbedContent)
            await pilot.press("6")
            await pilot.pause()
            assert tabs.active == "config"
            await _wait_for_dashboard(
                pilot,
                lambda: "Configuration unavailable." in str(app.query_one("#config-text", Static).render()),
            )
            await pilot.press("1")
            await pilot.pause()
            assert tabs.active == "now"
    asyncio.run(run())


def test_config_tab_loads_projection_once_and_reloads_on_refresh(tmp_path, monkeypatch):
    from textual.widgets import Static
    from snodo.dashboard.widgets.config_view import ConfigView

    calls = []

    def load():
        calls.append(len(calls) + 1)
        return _config_projection("jev" if len(calls) == 1 else "fresh")

    monkeypatch.setattr("snodo.dashboard.now_app.get_config_view", load)

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            assert calls == []
            await pilot.press("6")
            await _wait_for_dashboard(
                pilot,
                lambda: "jev" in str(app.query_one("#config-text", Static).render()),
            )
            text = str(app.query_one("#config-text", Static).render())
            assert "Model selection" in text and "900" in text
            assert app.query_one("#config-view", ConfigView)
            assert calls == [1]
            await pilot.press("1")
            await pilot.pause()
            await pilot.press("6")
            await pilot.pause()
            assert calls == [1]
            await pilot.press("r")
            await _wait_for_dashboard(
                pilot,
                lambda: "fresh" in str(app.query_one("#config-text", Static).render()),
            )
            assert calls == [1, 2]
    asyncio.run(run())


def test_config_tab_failure_shows_widget_unavailable_text(tmp_path, monkeypatch):
    from textual.widgets import Static

    def fail():
        raise RuntimeError("secret path /tmp/token-value")

    monkeypatch.setattr("snodo.dashboard.now_app.get_config_view", fail)

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("6")
            await _wait_for_dashboard(
                pilot,
                lambda: "Configuration unavailable." in str(app.query_one("#config-text", Static).render()),
            )
            text = str(app.query_one("#config-text", Static).render())
            assert text == "Configuration unavailable."
            assert "secret" not in text and "RuntimeError" not in text
    asyncio.run(run())

def _protocol_payload(name="Demo Protocol", protocol_id="demo-protocol"):
    return {
        "protocol": {
            "id": protocol_id,
            "name": name,
            "version": "1.0.0",
            "initial_mode": "producer",
            "effective_delivery": "local_merge",
            "disagreement_policy": "majority",
        },
        "modes": [],
        "validators": [],
        "execution": {
            "max_retries": 3,
            "branch_ttl_days": 7,
            "max_recovery_depth": 3,
            "max_total_fix_attempts": 10,
            "branch_prefix": "task",
            "delivery": "local_merge",
            "auto_merge": False,
            "parallel_runs": 2,
            "non_blocking": True,
        },
    }


def _protocol_text(app):
    from textual.widgets import Static

    return str(app.query_one("#protocol-text", Static).render())


def test_protocol_tab_exists_and_key_seven_selects_it(tmp_path, monkeypatch):
    from textual.widgets import TabPane
    from snodo.dashboard.widgets.protocol_view import ProtocolView

    monkeypatch.setattr(
        "snodo.dashboard.now_app.protocol_snapshot",
        lambda root: _protocol_payload(),
    )

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            pane = app.query_one("#protocol", TabPane)
            assert pane.id == "protocol"
            assert app.query_one("#protocol-view", ProtocolView)
            tabs = app.query_one("#dashboard-tabs", TabbedContent)
            await pilot.press("7")
            await pilot.pause()
            assert tabs.active == "protocol"
            await _wait_for_dashboard(
                pilot,
                lambda: "Demo Protocol" in _protocol_text(app),
            )
            await pilot.press("1")
            await pilot.pause()
            assert tabs.active == "now"

    asyncio.run(run())


def test_protocol_tab_loads_after_background_request_with_loading_text(tmp_path, monkeypatch):
    started, release = threading.Event(), threading.Event()
    calls = []

    def load(root):
        calls.append(root)
        started.set()
        assert release.wait(3)
        return _protocol_payload()

    monkeypatch.setattr("snodo.dashboard.now_app.protocol_snapshot", load)

    async def run():
        app = NowApp(str(tmp_path))
        try:
            async with app.run_test() as pilot:
                await pilot.pause()
                await pilot.press("7")
                assert "Loading protocol…" in _protocol_text(app)
                await _wait_for_dashboard(pilot, started.is_set)
                release.set()
                await _wait_for_dashboard(
                    pilot,
                    lambda: "Demo Protocol" in _protocol_text(app),
                )
                assert calls == [str(tmp_path)]
                assert "demo-protocol" in _protocol_text(app)
        finally:
            release.set()

    asyncio.run(run())


def test_protocol_tab_failure_shows_visible_message(tmp_path, monkeypatch):
    def fail(root):
        raise RuntimeError("protocol disk unreadable")

    monkeypatch.setattr("snodo.dashboard.now_app.protocol_snapshot", fail)

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("7")
            await _wait_for_dashboard(
                pilot,
                lambda: "Protocol unavailable: protocol disk unreadable" in _protocol_text(app),
            )
            assert _protocol_text(app) == "Protocol unavailable: protocol disk unreadable"

    asyncio.run(run())


def test_protocol_tab_renders_error_dictionary_message(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "snodo.dashboard.now_app.protocol_snapshot",
        lambda root: {"error": "Protocol file is invalid."},
    )

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("7")
            await _wait_for_dashboard(
                pilot,
                lambda: _protocol_text(app) == "Protocol file is invalid.",
            )
            assert _protocol_text(app) == "Protocol file is invalid."

    asyncio.run(run())


def test_protocol_stale_request_id_and_previous_project_results_dropped(tmp_path, monkeypatch):
    roots = [tmp_path / "one", tmp_path / "two"]

    def load(root):
        if root == str(roots[0]):
            return _protocol_payload("First Project", "first")
        return _protocol_payload("Second Project", "second")

    monkeypatch.setattr("snodo.dashboard.now_app.protocol_snapshot", load)

    async def run():
        app = NowApp(project_roots=[str(root) for root in roots])
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("7")
            await _wait_for_dashboard(
                pilot,
                lambda: "First Project" in _protocol_text(app),
            )
            old_request = app._protocol_request_id
            await pilot.press("p")
            await _wait_for_dashboard(
                pilot,
                lambda: "Second Project" in _protocol_text(app),
            )
            app._protocol_ready(old_request, _protocol_payload("Old Request", "old"))
            app._protocol_ready(
                app._protocol_request_id,
                _protocol_payload("Wrong Project", "wrong"),
                str(roots[0]),
            )
            await pilot.pause()
            text = _protocol_text(app)
            assert "Second Project" in text
            assert "Old Request" not in text and "Wrong Project" not in text

    asyncio.run(run())


def test_status_line_lists_protocol_tab_key(tmp_path):
    from textual.widgets import Static

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            app._snapshot_ready(_snapshot())
            await pilot.pause()
            status = app.query_one("#dashboard-status", Static).render().plain
            assert "1-7 tabs" in status

    asyncio.run(run())


def test_protocol_tab_is_read_only_and_leaves_protocol_files_unchanged(tmp_path, monkeypatch):
    from snodo.dashboard.protocol_snapshot import protocol_snapshot as real_snapshot

    source = (Path(__file__).resolve().parents[2] / ".snodo" / "protocol.yml").read_bytes()
    (tmp_path / ".snodo").mkdir()
    protocol_path = tmp_path / ".snodo" / "protocol.yml"
    protocol_path.write_bytes(source)

    def tree_state(root):
        return {
            str(path.relative_to(root)): (path.read_bytes() if path.is_file() else None)
            for path in sorted(root.rglob("*"))
        }

    before = tree_state(tmp_path)
    finished = []

    def load(root):
        result = real_snapshot(root)
        finished.append(root)
        return result

    monkeypatch.setattr("snodo.dashboard.now_app.protocol_snapshot", load)

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("7")
            await _wait_for_dashboard(
                pilot,
                lambda: "snodo-public" in _protocol_text(app),
            )
            await pilot.press("r")
            await _wait_for_dashboard(pilot, lambda: len(finished) >= 2)
            await pilot.press("1")
            await pilot.pause()
            await pilot.press("7")
            await pilot.pause()
            await pilot.press("1")
            await pilot.pause()

    asyncio.run(run())
    assert protocol_path.read_bytes() == source
    assert tree_state(tmp_path) == before
