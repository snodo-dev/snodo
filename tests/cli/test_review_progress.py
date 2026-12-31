"""Tests for the lines `snodo review` shows while the models work."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from snodo.cli.commands import review_cmd


_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def _repository(tmp_path: Path) -> tuple[Path, str, str]:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "symbolic-ref", "HEAD", "refs/heads/main")
    _git(root, "config", "user.email", "t@t.co")
    _git(root, "config", "user.name", "Test")
    (root / "quality.py").write_text("x = 1\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "base")
    base = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-qb", "feature")
    (root / "quality.py").write_text("x = 2\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "head")
    head = _git(root, "rev-parse", "HEAD")
    return root, base, head


def _answer(text: str) -> SimpleNamespace:
    return SimpleNamespace(
        result=text,
        error=None,
        usage=[{"input_tokens": 10, "output_tokens": 5}],
        trace={},
    )


def _findings_json(file: str = "quality.py", line: int = 1) -> str:
    return json.dumps(
        {
            "findings": [
                {
                    "file": file,
                    "line": line,
                    "wrong": "The guard is skipped.",
                    "effect": "A bad value reaches the store.",
                }
            ]
        }
    )


def _event(kind: str, detail: dict | None = None) -> SimpleNamespace:
    return SimpleNamespace(kind=kind, detail=detail or {})


def _tool(name: str, **arguments) -> SimpleNamespace:
    return _event("tool_turn", {"tools": [{"name": name, "arguments": arguments}]})


def _config(*, deadline_seconds: int = 120) -> dict:
    return {
        "llm": {
            "recon": {
                "models": [],
                "num_agents": 1,
                "max_tool_turns": 5,
                "max_tokens": 500,
                "deadline_seconds": deadline_seconds,
            }
        }
    }


class FakeTerminal:
    def __init__(self, *, columns: int = 100, lines: int = 20, tty: bool = True):
        self.columns = columns
        self.lines = lines
        self.tty = tty
        self.frames: list[str] = []

    def isatty(self) -> bool:
        return self.tty

    def write(self, text: str) -> int:
        self.frames.append(text)
        return len(text)

    def flush(self) -> None:
        pass

    @property
    def text(self) -> str:
        return "".join(self.frames)


def _frame_lines(frame: str) -> list[str]:
    return _ANSI.sub("", frame).replace("\r", "").splitlines()


def _args(**values):
    defaults = {
        "base": None,
        "head": None,
        "pr": None,
        "model": ["openai/alpha"],
        "output": None,
        "json": False,
    }
    defaults.update(values)
    return SimpleNamespace(**defaults)


@pytest.fixture
def clean_progress_env(monkeypatch):
    monkeypatch.delenv("SNODO_NO_SPINNER", raising=False)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-review-progress-test")


def _install_models(monkeypatch, function):
    monkeypatch.setattr("snodo.review.ask.call_agent_chain", function)


def test_models_show_steps_and_one_can_finish_before_the_other(
    tmp_path, monkeypatch, capsys, clean_progress_env,
):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)
    terminal = FakeTerminal(columns=100, lines=20)
    monkeypatch.setattr(sys, "stderr", terminal)
    beta_done = threading.Event()

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens,
             observer=None):
        if query.startswith("Below are findings"):
            numbers = [int(n) for n in re.findall(r"^(\d+)\. model:", query, re.M)]
            return _answer(json.dumps({"groups": [numbers]} if numbers else {"groups": []}))
        model = models[0]
        if observer:
            observer(_event("start"))
        if model == "openai/alpha":
            if observer:
                observer(_tool("read_file", path="quality.py"))
                observer(_tool("read_file", path="second.py"))
            beta_done.wait(3)
            time.sleep(0.18)
        else:
            if observer:
                observer(_tool("read_file", path="beta.py"))
            time.sleep(0.08)
            beta_done.set()
        return _answer(_findings_json())

    _install_models(monkeypatch, fake)

    assert review_cmd.review_command(
        _args(model=["openai/alpha", "openai/beta"]),
        config=_config(deadline_seconds=120),
    ) == 0

    assert "The guard is skipped." in capsys.readouterr().out
    frames = [_frame_lines(frame) for frame in terminal.frames]
    assert frames, "the terminal received no progress"

    initial = frames[0]
    assert any(
        "Asking 2 models" in line
        and "latest" in line
        and "120 s" in line
        and re.search(r"\d\d:\d\d:\d\d", line)
        for line in initial
    )

    assert any(
        any("openai/alpha" in line and "step 2" in line and "reading second.py" in line
            for line in frame)
        and any("openai/beta" in line and "done" in line for line in frame)
        for frame in frames
    ), terminal.text

    final = frames[-1]
    assert any(
        re.search(r"openai/alpha\s+\d+ s\s+done", line) for line in final
    )
    assert any(
        re.search(r"openai/beta\s+\d+ s\s+done", line) for line in final
    )


def test_a_model_that_fails_says_no_answer_with_its_time(
    tmp_path, monkeypatch, capsys, clean_progress_env,
):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)
    terminal = FakeTerminal(columns=100, lines=20)
    monkeypatch.setattr(sys, "stderr", terminal)

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens,
             observer=None):
        if query.startswith("Below are findings"):
            numbers = [int(n) for n in re.findall(r"^(\d+)\. model:", query, re.M)]
            return _answer(json.dumps({"groups": [numbers]} if numbers else {"groups": []}))
        model = models[0]
        if observer:
            observer(_event("start"))
        if model == "openai/broken":
            if observer:
                observer(_event("failure", {"error": "provider failed"}))
            raise RuntimeError("provider failed")
        return _answer(_findings_json())

    _install_models(monkeypatch, fake)

    assert review_cmd.review_command(
        _args(model=["openai/good", "openai/broken"]),
        config=_config(),
    ) == 0

    assert "The guard is skipped." in capsys.readouterr().out
    final = _frame_lines(terminal.frames[-1])
    assert any(
        re.search(r"openai/broken\s+\d+ s\s+no answer", line) for line in final
    ), final
    assert any(re.search(r"openai/good\s+\d+ s\s+done", line) for line in final)


def test_without_a_terminal_each_model_prints_start_and_end_lines(
    tmp_path, monkeypatch, capsys, clean_progress_env,
):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)
    log = FakeTerminal(tty=False)
    monkeypatch.setattr(sys, "stderr", log)

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens,
             observer=None):
        if query.startswith("Below are findings"):
            return _answer(json.dumps({"groups": []}))
        if observer:
            observer(_event("start"))
            observer(_tool("read_file", path="quality.py"))
        return _answer(_findings_json())

    _install_models(monkeypatch, fake)

    assert review_cmd.review_command(_args(), config=_config()) == 0
    assert "The guard is skipped." in capsys.readouterr().out

    output = log.text
    assert "\x1b" not in output
    lines = [line for line in output.splitlines() if line.strip()]
    assert lines[0].startswith("Asking 1 model")
    assert lines[1] == "openai/alpha  started"
    assert re.fullmatch(r"openai/alpha  \d+ s  done", lines[2])
    assert output.count("started") == 1
    assert output.count(" done") == 1


def test_json_stdout_is_unchanged_and_progress_stays_on_stderr(
    tmp_path, monkeypatch, capsys, clean_progress_env,
):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens,
             observer=None):
        if observer:
            observer(_event("start"))
            observer(_tool("read_file", path="quality.py"))
        return _answer(_findings_json())

    _install_models(monkeypatch, fake)

    terminal = FakeTerminal()
    monkeypatch.setattr(sys, "stderr", terminal)
    assert review_cmd.review_command(_args(json=True), config=_config()) == 0
    with_progress = json.loads(capsys.readouterr().out)
    assert terminal.text.strip()
    assert "Asking 1 model" in terminal.text

    monkeypatch.setenv("SNODO_NO_SPINNER", "1")
    quiet = FakeTerminal()
    monkeypatch.setattr(sys, "stderr", quiet)
    assert review_cmd.review_command(_args(json=True), config=_config()) == 0
    without_progress = json.loads(capsys.readouterr().out)
    assert quiet.text == ""

    def strip_times(value):
        if isinstance(value, dict):
            return {
                key: strip_times(item)
                for key, item in value.items()
                if key not in ("seconds", "model_seconds")
            }
        if isinstance(value, list):
            return [strip_times(item) for item in value]
        return value

    assert strip_times(with_progress) == strip_times(without_progress)
    assert with_progress["schema"] == "snodo.review.v1"


def test_progress_lines_fit_the_terminal_and_switching_it_off_silences_them(
    tmp_path, monkeypatch, capsys, clean_progress_env,
):
    root, _base, _head = _repository(tmp_path)
    monkeypatch.chdir(root)
    terminal = FakeTerminal(columns=30, lines=2)
    monkeypatch.setattr(sys, "stderr", terminal)

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens,
             observer=None):
        if query.startswith("Below are findings"):
            numbers = [int(n) for n in re.findall(r"^(\d+)\. model:", query, re.M)]
            return _answer(json.dumps({"groups": [numbers]} if numbers else {"groups": []}))
        if observer:
            observer(_event("start"))
            observer(_tool("read_file", path="a-very-long-file-name.py"))
        return _answer(_findings_json())

    _install_models(monkeypatch, fake)
    assert review_cmd.review_command(
        _args(model=["openai/alpha", "openai/beta"]),
        config=_config(),
    ) == 0
    capsys.readouterr()

    for frame in terminal.frames:
        lines = _frame_lines(frame)
        assert len(lines) <= 2
        assert all(len(line) <= 30 for line in lines), lines

    monkeypatch.setenv("SNODO_NO_SPINNER", "1")
    quiet = FakeTerminal()
    monkeypatch.setattr(sys, "stderr", quiet)
    assert review_cmd.review_command(_args(), config=_config()) == 0
    assert quiet.text == ""
