"""Tests for the line written when a silent coder is stopped.

FILE: tests/coders/test_silent_stop.py
"""

import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

from snodo.coders.base import CoderTimeoutError
from snodo.coders.subprocess_adapter import (
    SubprocessCoderAdapter,
    _summarize_running_descendants,
)
from snodo.core.interfaces import TaskSpec


class _ScriptedAdapter(SubprocessCoderAdapter):
    coder_name: str = "scripted-test"
    binary: str = "scripted-test"
    model_prefix: str = "scripted-test/"
    install_hint: str = "n/a — test adapter"

    _argv: list[str] = []

    def _build_argv(self, prompt: str, project_root: str, model: str) -> list[str]:
        return list(self._argv)


def _script(tmp_path: Path, name: str, body: str) -> Path:
    path = tmp_path / f"{name}.py"
    path.write_text(body)
    return path


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    return ws


def _run_to_silence(tmp_path: Path, workspace: Path, name: str, body: str):
    script = _script(tmp_path, name, body)
    adapter = _ScriptedAdapter(
        workspace=workspace, timeout_seconds=10, silence_timeout_seconds=1.0
    )
    adapter._argv = [sys.executable, "-u", str(script), "TOP-SECRET-ARGUMENT"]
    streamed: list[str] = []
    adapter.progress_callback = streamed.append
    started = time.monotonic()
    with pytest.raises(CoderTimeoutError) as exc_info:
        adapter.implement(TaskSpec(description="silent", constraints=[]))
    elapsed = time.monotonic() - started
    return adapter, streamed, exc_info.value, elapsed


_CHILD_SCRIPT = """
import subprocess
import sys
import time

child_code = (
    "import signal, sys, time\\n"
    "def _term(sig, frame):\\n"
    "    print('CHILD-ENDED', flush=True)\\n"
    "    sys.exit(0)\\n"
    "signal.signal(signal.SIGTERM, _term)\\n"
    "time.sleep(120)\\n"
)
subprocess.Popen([sys.executable, "-u", "-c", child_code, sys.argv[1]])
time.sleep(120)
"""

_SILENT_SCRIPT = """
import time
time.sleep(120)
"""

_FINISHED_SCRIPT = """
print("DONE", flush=True)
"""


class TestSilenceStopProcessLine:
    def test_sleeping_child_is_named_before_the_stop_ends_it(
        self, tmp_path: Path, workspace: Path
    ):
        _, streamed, error, _ = _run_to_silence(
            tmp_path, workspace, "with_child", _CHILD_SCRIPT
        )

        notices = [line for line in streamed if line.startswith("[snodo] ")]
        assert len(notices) == 1
        notice = notices[0]
        assert "silent" in notice.lower()
        assert "python" in notice.lower()
        assert "running" in notice.lower()
        assert "messages after this line" in notice.lower()
        assert "caused by the stop" in notice.lower()

        ended = [i for i, line in enumerate(streamed) if "CHILD-ENDED" in line]
        assert ended, "child did not report its termination"
        notice_index = streamed.index(notice)
        assert all(notice_index < i for i in ended)

        # The same list is in the message logged and raised for the stop.
        assert "python" in str(error).lower()

    def test_no_child_says_nothing_was_running(
        self, tmp_path: Path, workspace: Path
    ):
        _, streamed, error, _ = _run_to_silence(
            tmp_path, workspace, "without_child", _SILENT_SCRIPT
        )

        notices = [line for line in streamed if line.startswith("[snodo] ")]
        assert len(notices) == 1
        notice = notices[0]
        assert "no child processes" in notice.lower()
        assert "none" in notice.lower()
        assert "no child processes" in str(error).lower()

    def test_child_argument_like_a_secret_is_never_shown(
        self, tmp_path: Path, workspace: Path
    ):
        adapter, streamed, error, _ = _run_to_silence(
            tmp_path, workspace, "with_secret", _CHILD_SCRIPT
        )

        assert "TOP-SECRET-ARGUMENT" not in "\n".join(streamed)
        assert "TOP-SECRET-ARGUMENT" not in str(error)
        assert "TOP-SECRET-ARGUMENT" not in (adapter.last_timeout_tail or "")
        assert "TOP-SECRET-ARGUMENT" not in (adapter.last_output_tail or "")

    def test_failure_to_read_processes_still_stops_the_coder(
        self, tmp_path: Path, workspace: Path
    ):
        script = _script(tmp_path, "read_failure", _SILENT_SCRIPT)
        adapter = _ScriptedAdapter(
            workspace=workspace, timeout_seconds=10, silence_timeout_seconds=1.0
        )
        adapter._argv = [sys.executable, "-u", str(script)]
        streamed: list[str] = []
        adapter.progress_callback = streamed.append

        started = time.monotonic()
        with mock.patch(
            "snodo.coders.subprocess_adapter._summarize_running_descendants",
            side_effect=RuntimeError("process list unavailable"),
        ):
            with pytest.raises(CoderTimeoutError):
                adapter.implement(TaskSpec(description="silent", constraints=[]))

        assert time.monotonic() - started < 5
        assert any("could not be read" in line for line in streamed)

    def test_coder_that_ends_by_itself_prints_no_stop_line(
        self, tmp_path: Path, workspace: Path
    ):
        script = _script(tmp_path, "finished", _FINISHED_SCRIPT)
        adapter = _ScriptedAdapter(
            workspace=workspace, timeout_seconds=10, silence_timeout_seconds=5.0
        )
        adapter._argv = [sys.executable, "-u", str(script)]
        streamed: list[str] = []
        adapter.progress_callback = streamed.append

        result = adapter._run_subprocess(adapter._argv, str(workspace))

        assert result.returncode == 0
        assert "DONE" in result.stdout
        assert not any(line.startswith("[snodo] ") for line in streamed)
        assert not any("messages after this line" in line.lower() for line in streamed)

    def test_at_most_five_processes_listed_longest_first(self):
        now = time.time()

        class FakeProcess:
            def __init__(self, name: str, age: float):
                self._name = name
                self._created = now - age

            def is_running(self) -> bool:
                return True

            def status(self) -> str:
                return "running"

            def name(self) -> str:
                return self._name

            def create_time(self) -> float:
                return self._created

            def cmdline(self):
                raise AssertionError("cmdline must never be read")

        processes = {
            i: FakeProcess(f"proc{i}", age=i)
            for i in range(7)
        }
        summary = _summarize_running_descendants(processes)

        ordered = [f"proc{i}" for i in range(6, 1, -1)]
        positions = [summary.index(name) for name in ordered]
        assert positions == sorted(positions)
        assert "proc0" not in summary
        assert "proc1" not in summary
        assert "and 2 more" in summary


def test_existing_wall_clock_timeout_prints_no_stop_line(tmp_path: Path, workspace: Path):
    script = _script(tmp_path, "wall_clock", _SILENT_SCRIPT)
    adapter = _ScriptedAdapter(
        workspace=workspace, timeout_seconds=1, silence_timeout_seconds=5.0
    )
    streamed: list[str] = []
    adapter.progress_callback = streamed.append

    with pytest.raises(subprocess.TimeoutExpired) as exc_info:
        adapter._run_subprocess([sys.executable, "-u", str(script)], str(workspace))

    assert getattr(exc_info.value, "silence_halted", False) is False
    assert not any(line.startswith("[snodo] ") for line in streamed)
