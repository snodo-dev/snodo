"""Task detail modal for the terminal dashboard."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from collections.abc import Callable

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.screen import ModalScreen
from textual.widgets import Footer, RichLog, Static

MAX_LOG_LINES = 3000
NO_LOG_MESSAGE = "No log is available for this task; it may be running in the foreground"
USAGE_REFRESH_SECONDS = 1.0
TERMINAL_JOB_STATUSES = {"completed", "failed", "cancelled", "unmerged", "blocked"}


class TaskDetailScreen(ModalScreen[None]):
    """Show task facts and follow its background job log."""

    BINDINGS = [("escape", "close", "Close")]
    DEFAULT_CSS = """
    TaskDetailScreen { layout: vertical; }
    #task-detail-header { height: auto; max-height: 8; padding: 1; background: $surface; }
    #task-detail-usage { height: auto; max-height: 16; padding: 0 1; }
    #task-detail-log { height: 1fr; border: round $primary; }
    #task-detail-keys { height: 1; padding: 0 1; color: $text-muted; }
    """

    def __init__(self, plan: str, task_id: str, status: str, wave: str,
                 phase: str, elapsed: str, validator_summary: str,
                 job_id: str | None = None, project_root: str | None = None,
                 command_runner: Callable[..., subprocess.Popen] | None = None) -> None:
        super().__init__()
        self.plan, self.task_id, self.status = plan, task_id, status
        self.wave, self.phase, self.elapsed = wave, phase, elapsed
        self.validator_summary, self.job_id = validator_summary, job_id
        self.project_root = project_root or str(Path.cwd())
        self._log_worker = None
        self._usage_timer = None
        self.command_runner = command_runner or subprocess.Popen
        self._process = None
        self.job_facts: dict[str, str] | None = None

    def compose(self) -> ComposeResult:
        yield Static(self._header_text(), id="task-detail-header")
        yield Static("", id="task-detail-usage")
        yield RichLog(id="task-detail-log", wrap=True, max_lines=MAX_LOG_LINES, markup=False)
        yield Static("Esc close  ·  ↑/↓ scroll", id="task-detail-keys")
        yield Footer()

    def on_mount(self) -> None:
        job_id = self.job_id or self._find_job()
        if self.job_id and not self.plan and not self.task_id:
            from snodo.dashboard.task_job import job_facts
            self.job_facts = job_facts(self.project_root, self.job_id)
            self.query_one("#task-detail-header", Static).update(self._header_text())
        if not job_id:
            self.query_one("#task-detail-log", RichLog).write(NO_LOG_MESSAGE)
            return
        self.job_id = job_id
        self.query_one("#task-detail-header", Static).update(self._header_text())
        state = self._show_usage(job_id)
        if not self._is_terminal(state):
            self._usage_timer = self.set_interval(
                USAGE_REFRESH_SECONDS, lambda: self._refresh_usage(job_id)
            )
        log = self.query_one("#task-detail-log", RichLog)
        if self.job_facts is None and not self.plan and not self.task_id:
            log.write(f"No record found for this job {job_id}")
        else:
            log.write(f"Waiting for output from job {job_id} (a queue prints once its first plan starts)")
        self._log_worker = self._follow(job_id)


    def _header_text(self) -> str:
        if self.job_id and not self.plan and not self.task_id:
            facts = self.job_facts
            if facts is None:
                return f"Job: {self.job_id}"
            title = " · ".join(value for value in (facts.get("job_type"), facts.get("title")) if value)
            lines = [title or f"Job: {self.job_id}"]
            if facts.get("status"):
                lines.append(f"Status: {facts['status']}")
            if facts.get("elapsed"):
                lines.append(f"Elapsed: {facts['elapsed']}")
            lines.append(f"Job: {self.job_id}\nLog: snodo logs {self.job_id} --watch")
            return "\n".join(lines)
        return (f"Task: {self.plan}:{self.task_id}  ·  Status: {self.status}\n"
                f"Wave: {self.wave}  ·  Phase: {self.phase}  ·  Elapsed: {self.elapsed}\n"
                f"Validators: {self.validator_summary}  ·  Job: {self.job_id or '—'}"
                + (f"\nLog: snodo logs {self.job_id} --watch" if self.job_id else ""))

    def _find_job(self) -> str | None:
        from snodo.dashboard.task_job import resolve_task_job
        return resolve_task_job(self.project_root, self.plan, self.task_id)

    def _read_state(self, job_id: str) -> dict | None:
        state_path = Path(self.project_root) / ".snodo" / "jobs" / job_id / "state.json"
        try:
            value = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError, AttributeError):
            return None
        return value if isinstance(value, dict) else None

    def _is_terminal(self, state: dict | None) -> bool:
        status = state.get("status") if isinstance(state, dict) else None
        return isinstance(status, str) and status in TERMINAL_JOB_STATUSES

    def _show_usage(self, job_id: str) -> dict | None:
        state = self._read_state(job_id)
        self._render_usage(state)
        return state

    def _render_usage(self, state: dict | None) -> None:
        if not isinstance(state, dict):
            return
        try:
            usage = state.get("usage", [])
            records = [r for r in usage if isinstance(r, dict)] if isinstance(usage, list) else []
        except (TypeError, AttributeError):
            return
        if records:
            from snodo.dashboard.widgets.usage_table import usage_table
            from snodo.usage_summary import summarize_usage
            self.query_one("#task-detail-usage", Static).update(usage_table(summarize_usage(records)))

    def _refresh_usage(self, job_id: str) -> None:
        state = self._read_state(job_id)
        if state is None:
            return
        self._render_usage(state)
        if self._is_terminal(state):
            self._stop_usage_timer()

    def _stop_usage_timer(self) -> None:
        if self._usage_timer is not None:
            self._usage_timer.stop()
            self._usage_timer = None

    @work(thread=True, exclusive=True, group="task-log", exit_on_error=False)
    def _follow(self, job_id: str) -> None:
        from textual.worker import get_current_worker
        worker = get_current_worker()
        executable = shutil.which("snodo")
        command = [executable, "logs", job_id, "--watch"] if executable else [sys.executable, "-m", "snodo", "logs", job_id, "--watch"]
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        try:
            self._process = self.command_runner(command, cwd=self.project_root, env=env,
                                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                                text=True, bufsize=1)
            for line in self._process.stdout:
                if worker.is_cancelled:
                    self._process.terminate()
                    return
                self.app.call_from_thread(self._write_log, line.rstrip("\n"))
            code = self._process.wait()
            if code and not worker.is_cancelled:
                self.app.call_from_thread(self._write_log, f"snodo logs exited with status {code}")
            if not worker.is_cancelled:
                self.app.call_from_thread(self._refresh_usage, job_id)
        except Exception as exc:
            if not worker.is_cancelled:
                self.app.call_from_thread(self._write_log, str(exc))
                self.app.call_from_thread(self._refresh_usage, job_id)

    def _write_log(self, line: str) -> None:
        log = self.query_one("#task-detail-log", RichLog)
        at_end = log.scroll_y >= log.max_scroll_y
        if log.lines and "Waiting for output from job" in str(log.lines[0]):
            log.clear()
        log.write(Text.from_ansi(line))
        if at_end:
            log.scroll_end(animate=False)

    def on_unmount(self) -> None:
        self._stop_usage_timer()

    def action_close(self) -> None:
        self._stop_usage_timer()
        if self._log_worker is not None:
            self._log_worker.cancel()
        if self._process is not None and self._process.poll() is None:
            self._process.terminate()
        self.dismiss()
