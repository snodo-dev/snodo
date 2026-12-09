import asyncio
from unittest.mock import MagicMock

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
            assert NO_LOG_MESSAGE in " ".join(str(line) for line in screen.query_one(RichLog).lines)
            await pilot.press("escape")
    asyncio.run(run())


def test_detail_displays_existing_job_log_lines(tmp_path):
    async def run():
        process = MagicMock()
        process.stdout = iter(["sample output\n"])
        process.wait.return_value = 0
        process.poll.return_value = None
        runner = MagicMock(return_value=process)
        app = _Host()
        async with app.run_test() as pilot:
            screen = TaskDetailScreen("p", "t", "completed", "1", "done", "2s", "passed", job_id="j_test", project_root=str(tmp_path), command_runner=runner)
            app.push_screen(screen)
            await pilot.pause(0.3)
            header = str(screen.query_one("#task-detail-header").render())
            assert "Job: j_test" in header and "Log: snodo logs j_test --watch" in header
            args, kwargs = runner.call_args
            assert args[0][-4:] == ["logs", "j_test", "--watch"] or args[0][-3:] == ["logs", "j_test", "--watch"]
            assert kwargs["env"]["PYTHONUNBUFFERED"] == "1"
            assert "sample output" in " ".join(str(line) for line in screen.query_one(RichLog).lines)
            screen._process = process
            await pilot.press("escape")
            assert process.terminate.called
    asyncio.run(run())
