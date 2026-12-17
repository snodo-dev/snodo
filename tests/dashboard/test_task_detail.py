import asyncio
from io import StringIO
from unittest.mock import MagicMock

from textual.app import App, ComposeResult
from rich.console import Console
from textual.widgets import RichLog, Static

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


def test_detail_displays_usage_table_from_job_state(tmp_path):
    async def run():
        job_dir = tmp_path / ".snodo" / "jobs" / "j_usage"
        job_dir.mkdir(parents=True)
        (job_dir / "state.json").write_text(
            '{"usage": [{"role": "coder", "input_tokens": 12345, "output_tokens": 678, '
            '"duration_ms": 1000, "model": "vendor/coder-model"}, {"role": "validator", "input_tokens": 2345, '
            '"output_tokens": 321, "duration_ms": 500}]}', encoding="utf-8")
        process = MagicMock()
        process.stdout = iter([])
        process.wait.return_value = 0
        process.poll.return_value = None
        app = _Host()
        async with app.run_test() as pilot:
            screen = TaskDetailScreen("p", "t", "completed", "1", "done", "2s", "passed",
                                      job_id="j_usage", project_root=str(tmp_path),
                                      command_runner=MagicMock(return_value=process))
            app.push_screen(screen)
            await pilot.pause(0.2)
            usage_block = screen.query_one("#task-detail-usage", Static)
            output = StringIO()
            Console(file=output, width=120).print(usage_block.content)
            usage = output.getvalue()
            assert "Role" in usage and "Input tokens" in usage
            assert "12,345" in usage
            assert "vendor/coder-model" in usage
            assert "|" not in usage
            await pilot.press("escape")
    asyncio.run(run())


def test_detail_usage_block_is_empty_without_usage_records(tmp_path):
    async def run():
        job_dir = tmp_path / ".snodo" / "jobs" / "j_empty"
        job_dir.mkdir(parents=True)
        (job_dir / "state.json").write_text('{"usage": []}', encoding="utf-8")
        process = MagicMock()
        process.stdout = iter([])
        process.wait.return_value = 0
        process.poll.return_value = None
        app = _Host()
        async with app.run_test() as pilot:
            screen = TaskDetailScreen("p", "t", "completed", "1", "done", "2s", "passed",
                                      job_id="j_empty", project_root=str(tmp_path),
                                      command_runner=MagicMock(return_value=process))
            app.push_screen(screen)
            await pilot.pause(0.2)
            usage = screen.query_one("#task-detail-usage", Static)
            assert not usage.render().plain
            await pilot.press("escape")
    asyncio.run(run())


def test_job_detail_shows_record_facts_and_waiting_line(tmp_path):
    async def run():
        job_id = "j_123456789abc"
        directory = tmp_path / ".snodo" / "jobs" / job_id
        directory.mkdir(parents=True)
        (directory / "state.json").write_text(
            '{"job_type":"queue","status":"running","started_at":1000}', encoding="utf-8")
        (directory / "task.json").write_text('{"queue":"nightly"}', encoding="utf-8")
        process = MagicMock()
        process.stdout = iter([])
        process.wait.return_value = 0
        process.poll.return_value = None
        app = _Host()
        async with app.run_test() as pilot:
            screen = TaskDetailScreen("", "", "", "", "", "", "", job_id,
                                      project_root=str(tmp_path),
                                      command_runner=MagicMock(return_value=process))
            app.push_screen(screen)
            await pilot.pause(0.2)
            header = screen.query_one("#task-detail-header").render().plain
            assert "queue" in header and "nightly" in header and "running" in header
            assert "Elapsed: " in header and "Task: :" not in header
            log = " ".join(str(line) for line in screen.query_one(RichLog).lines)
            assert f"Waiting for output from job {job_id}" in log
            await pilot.press("escape")
    asyncio.run(run())


def _rendered_usage(screen):
    output = StringIO()
    Console(file=output, width=120).print(screen.query_one("#task-detail-usage", Static).content)
    return output.getvalue()


async def _wait_for(pilot, predicate, timeout=3.0):
    elapsed = 0.0
    while elapsed < timeout:
        if predicate():
            return
        await pilot.pause(0.05)
        elapsed += 0.05
    assert predicate()


def test_detail_usage_table_refreshes_while_job_runs(tmp_path):
    async def run():
        job_dir = tmp_path / ".snodo" / "jobs" / "j_live"
        job_dir.mkdir(parents=True)
        state_path = job_dir / "state.json"
        first = ('{"status": "running", "usage": [{"role": "validator", "input_tokens": 2345, '
                 '"output_tokens": 321, "duration_ms": 500}]}')
        state_path.write_text(first, encoding="utf-8")
        process = MagicMock()
        process.stdout = iter([])
        process.wait.return_value = 0
        process.poll.return_value = None
        app = _Host()
        async with app.run_test() as pilot:
            screen = TaskDetailScreen("p", "t", "running", "1", "coding", "2s", "running",
                                      job_id="j_live", project_root=str(tmp_path),
                                      command_runner=MagicMock(return_value=process))
            app.push_screen(screen)
            await pilot.pause(0.2)
            usage = _rendered_usage(screen)
            assert "validator" in usage
            assert "coder" not in usage

            second = ('{"status": "running", "usage": ['
                      '{"role": "validator", "input_tokens": 2345, "output_tokens": 321, "duration_ms": 500}, '
                      '{"role": "coder", "input_tokens": 12345, "output_tokens": 678, '
                      '"duration_ms": 1000, "model": "vendor/coder-model"}]}')
            state_path.write_text(second, encoding="utf-8")
            await _wait_for(pilot, lambda: "coder" in _rendered_usage(screen))
            usage = _rendered_usage(screen)
            assert "12,345" in usage
            assert "vendor/coder-model" in usage

            state_path.write_text(second.replace('"running"', '"completed"'), encoding="utf-8")
            await _wait_for(pilot, lambda: screen._usage_timer is None)
            await pilot.press("escape")
    asyncio.run(run())


def test_detail_usage_table_keeps_rows_when_state_is_missing_or_partial(tmp_path):
    async def run():
        job_dir = tmp_path / ".snodo" / "jobs" / "j_partial"
        job_dir.mkdir(parents=True)
        state_path = job_dir / "state.json"
        state_path.write_text(
            '{"status": "running", "usage": [{"role": "coder", "input_tokens": 12345, '
            '"output_tokens": 678, "duration_ms": 1000}]}', encoding="utf-8")
        process = MagicMock()
        process.stdout = iter([])
        process.wait.return_value = 0
        process.poll.return_value = None
        app = _Host()
        async with app.run_test() as pilot:
            screen = TaskDetailScreen("p", "t", "running", "1", "coding", "2s", "running",
                                      job_id="j_partial", project_root=str(tmp_path),
                                      command_runner=MagicMock(return_value=process))
            app.push_screen(screen)
            await pilot.pause(0.2)
            assert "12,345" in _rendered_usage(screen)

            state_path.write_text('{"status": "running", "usage": [', encoding="utf-8")
            await pilot.pause(1.2)
            assert "12,345" in _rendered_usage(screen)

            state_path.unlink()
            await pilot.pause(1.2)
            assert "12,345" in _rendered_usage(screen)
            await pilot.press("escape")
    asyncio.run(run())
