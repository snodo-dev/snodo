"""Tests for the read-only recon detail screen."""

import asyncio
import json

from textual.app import App, ComposeResult
from textual.widgets import Markdown, Static

from snodo.dashboard.recon_detail import ReconDetailScreen


class _Host(App):
    def compose(self) -> ComposeResult:
        yield Static("")


def _write_recon(root, recon_id, state, results):
    directory = root / ".snodo" / "recons" / recon_id
    directory.mkdir(parents=True)
    (directory / "state.json").write_text(json.dumps(state), encoding="utf-8")
    (directory / "results.json").write_text(json.dumps(results), encoding="utf-8")


def test_finished_recon_renders_question_and_answers_as_markdown(tmp_path):
    _write_recon(tmp_path, "done-1", {
        "recon_id": "done-1", "status": "complete", "query": "**Question**", "agents": ["a", "b"],
        "created_at": "2026-12-09T00:00:00+00:00",
    }, [
        {"agent": "agent-a", "result": "# Answer A", "model": "m1", "usage": {}},
        {"agent": "agent-b", "result": "Answer B", "model": "m2", "usage": {}},
    ])

    async def run():
        app = _Host()
        async with app.run_test() as pilot:
            app.push_screen(ReconDetailScreen("done-1", tmp_path))
            await pilot.pause()
            markdown = list(app.screen.query(Markdown))
            assert len(markdown) == 3
            assert markdown[0].source == "**Question**"
            assert markdown[1].source == "# Answer A"
            assert markdown[2].source == "Answer B"
            assert "complete" in app.screen.query_one("#recon-detail-header", Static).render().plain
            await pilot.press("escape")
            await pilot.pause()
            assert not isinstance(app.screen, ReconDetailScreen)

    asyncio.run(run())


def test_running_recon_shows_log_failed_and_running_agents(tmp_path):
    _write_recon(tmp_path, "live-1", {
        "recon_id": "live-1", "status": "running", "query": "Find risks", "agents": ["done", "bad", "working"],
        "created_at": "2026-12-09T00:00:00+00:00",
    }, [
        {"agent": "done", "result": "**Found one**"},
        {"agent": "bad", "error": "provider unavailable"},
    ])

    async def run():
        app = _Host()
        async with app.run_test() as pilot:
            app.push_screen(ReconDetailScreen("live-1", tmp_path))
            await pilot.pause()
            all_text = " ".join(widget.render().plain for widget in app.screen.query(Static))
            assert "snodo logs live-1 --watch" in all_text
            assert "Failed: provider unavailable" in all_text
            assert "working" in all_text and "Running" in all_text
            assert any(widget.source == "**Found one**" for widget in app.screen.query(Markdown))

    asyncio.run(run())


def test_running_recon_follows_log_lines(tmp_path):


    calls = []

    class Process:
        stdout = iter(["live output\n"])
        def wait(self): return 0
        def poll(self): return 0
        def terminate(self): pass

    def runner(command, **kwargs):
        calls.append(command)
        return Process()

    _write_recon(tmp_path, "live-log", {"status": "running", "query": "Q", "agents": []}, [])

    async def run():
        app = _Host()
        async with app.run_test() as pilot:
            app.push_screen(ReconDetailScreen("live-log", tmp_path, command_runner=runner))
            await pilot.pause(0.2)
            screen = app.screen
            assert calls and calls[0][-3:] == ["logs", "live-log", "--watch"]
            log = screen.query_one("#recon-detail-log")
            assert "live output" in str(log.lines)
            await pilot.press("escape")

    asyncio.run(run())


def test_completed_recon_does_not_start_log(tmp_path):
    calls = []
    _write_recon(tmp_path, "done-log", {"status": "complete", "query": "Q"}, [])
    async def run():
        app = _Host()
        async with app.run_test() as pilot:
            app.push_screen(ReconDetailScreen("done-log", tmp_path, command_runner=lambda *a, **k: calls.append(a)))
            await pilot.pause()
            assert not calls
            assert not app.screen.query("#recon-detail-log")
    asyncio.run(run())


def test_close_terminates_running_log_process(tmp_path):
    class Process:
        stdout = iter(())
        terminated = False
        def wait(self): return 0
        def poll(self): return None if not self.terminated else 0
        def terminate(self): self.terminated = True
    process = Process()
    _write_recon(tmp_path, "close-log", {"status": "running", "query": "Q"}, [])
    async def run():
        app = _Host()
        async with app.run_test() as pilot:
            app.push_screen(ReconDetailScreen("close-log", tmp_path, command_runner=lambda *a, **k: process))
            await pilot.pause()
            await pilot.press("escape")
            assert process.terminated
    asyncio.run(run())


def test_age_uses_clock_format(tmp_path):
    from datetime import datetime, timedelta, timezone
    created = (datetime.now(timezone.utc) - timedelta(seconds=95)).isoformat()
    _write_recon(tmp_path, "age", {"status": "complete", "created_at": created}, [])
    screen = ReconDetailScreen("age", tmp_path)
    assert screen._age == "1:35"
