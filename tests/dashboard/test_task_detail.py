"""Headless tests for the task detail modal."""

import asyncio

from textual.app import App, ComposeResult
from textual.widgets import RichLog

from snodo.dashboard.task_detail import NO_LOG_MESSAGE, TaskDetailScreen


class _Host(App):
    def compose(self) -> ComposeResult:
        yield from ()


def test_detail_header_log_unavailable_and_escape(tmp_path):
    async def run():
        app = _Host()
        async with app.run_test() as pilot:
            screen = TaskDetailScreen("plan", "task", "running", "1", "coding", "2s", "ok", project_root=str(tmp_path))
            app.push_screen(screen)
            await pilot.pause(0.2)
            assert "plan:task" in str(screen.query_one("#task-detail-header").render())
            log = screen.query_one(RichLog)
            assert NO_LOG_MESSAGE in " ".join(str(line) for line in log.lines)
            await pilot.press("escape")
            await pilot.pause()
            assert not isinstance(app.screen, TaskDetailScreen)
    asyncio.run(run())


def test_detail_displays_existing_job_log_lines(tmp_path):
    async def run():
        folder = tmp_path / ".snodo" / "jobs" / "j_test"
        folder.mkdir(parents=True)
        (folder / "stdout.log").write_text("first line\nappended line\n")
        (folder / "state.json").write_text('{"status":"completed","usage":[]}')
        app = _Host()
        async with app.run_test() as pilot:
            screen = TaskDetailScreen("plan", "task", "completed", "1", "done", "2s", "passed",
                                      job_id="j_test", project_root=str(tmp_path))
            app.push_screen(screen)
            await pilot.pause(0.5)
            rendered = " ".join(str(line) for line in screen.query_one(RichLog).lines)
            assert "first line" in rendered
            assert "appended line" in rendered
            await pilot.press("escape")
            await pilot.pause()
    asyncio.run(run())
