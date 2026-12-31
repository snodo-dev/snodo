"""Tests for the record `snodo review` keeps in the snodo home."""

from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from snodo.cli.commands import review_cmd
from snodo.infrastructure import review_runs
from snodo.review import run_record


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def _repository(tmp_path: Path) -> tuple[Path, str, str]:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "symbolic-ref", "HEAD", "refs/heads/main")
    _git(root, "config", "user.email", "t@t.co")
    _git(root, "config", "user.name", "Test")
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "base")
    base = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-qb", "feature")
    (root / "a.py").write_text("x = 2\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "head")
    head = _git(root, "rev-parse", "HEAD")
    return root, base, head


def _answer(text: str, *, input_tokens: int = 10, output_tokens: int = 5):
    return SimpleNamespace(
        result=text,
        error=None,
        usage=[{"input_tokens": input_tokens, "output_tokens": output_tokens}],
        trace={},
    )


def _findings_json(*lines: int) -> str:
    return json.dumps(
        {
            "findings": [
                {
                    "file": "a.py",
                    "line": line,
                    "wrong": f"The guard is skipped at {line}.",
                    "effect": "A bad value reaches the store.",
                }
                for line in (lines or (1,))
            ]
        }
    )


def _event(kind: str, detail: dict | None = None):
    return SimpleNamespace(kind=kind, detail=detail or {})


def _groups_answer(query: str):
    numbers = [int(n) for n in re.findall(r"^(\d+)\. model:", query, re.M)]
    return _answer(json.dumps({"groups": [[number] for number in numbers]}))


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


def _records(home: Path) -> list[dict]:
    directory = home / "reviews"
    if not directory.is_dir():
        return []
    rows = []
    for path in sorted(directory.glob("*.json")):
        rows.append(json.loads(path.read_text(encoding="utf-8")))
    return rows


def _wait_for(predicate, *, timeout: float = 2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.01)
    return predicate()


@pytest.fixture
def home(tmp_path, monkeypatch):
    directory = tmp_path / "snodo-home"
    monkeypatch.setenv("SNODO_HOME", str(directory))
    monkeypatch.delenv("CI", raising=False)
    return directory


@pytest.fixture
def key(monkeypatch, home):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-review-record-test")


@pytest.fixture
def repo(tmp_path, monkeypatch, home, key):
    root, base, head = _repository(tmp_path)
    monkeypatch.chdir(root)
    return root, base, head


def test_record_exists_before_the_first_model_is_asked_and_lists_every_model(
    repo, home, monkeypatch, capsys,
):
    root, base, _head = repo
    seen: list[dict] = []
    lock = __import__("threading").Lock()

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens,
             observer=None):
        if query.startswith("Below are findings"):
            return _groups_answer(query)
        with lock:
            if not seen:
                seen.extend(_records(home))
        return _answer(_findings_json())

    monkeypatch.setattr("snodo.review.ask.call_agent_chain", fake)

    assert review_cmd.review_command(
        _args(model=["openai/alpha", "openai/beta"])
    ) == 0

    assert len(seen) == 1
    record = seen[0]
    assert record["id"].startswith("review_")
    assert record["status"] == "running"
    assert record["project"] == str(root.resolve())
    assert record["base"] == base[:7]
    assert [model["model"] for model in record["models"]] == [
        "openai/alpha", "openai/beta",
    ]
    assert [model["steps"] for model in record["models"]] == [0, 0]
    assert [model["answered"] for model in record["models"]] == [False, False]
    capsys.readouterr()


def test_progress_is_shown_in_the_record_as_models_step_answer_and_give_up(
    repo, home, monkeypatch, capsys,
):
    monkeypatch.setattr(run_record, "UPDATE_INTERVAL_SECONDS", 0.0)
    finished_alpha = __import__("threading").Event()

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens,
             observer=None):
        if query.startswith("Below are findings"):
            return _groups_answer(query)
        model = models[0]
        if model == "openai/alpha":
            observer(_event("start"))
            observer(_event("tool_turn", {"tools": [{"name": "read_file", "arguments": {"path": "a.py"}}]}))
            record = _records(home)[0]
            alpha = {m["model"]: m for m in record["models"]}["openai/alpha"]
            assert alpha["steps"] == 1
            assert alpha["answered"] is False
            observer(_event("tool_turn", {"tools": [{"name": "read_file", "arguments": {"path": "a.py"}}]}))
            finished_alpha.set()
            return _answer(_findings_json())
        finished_alpha.wait(2)
        _wait_for(
            lambda: {
                m["model"]: m for m in _records(home)[0]["models"]
            }["openai/alpha"]["answered"]
        )
        record = _records(home)[0]
        alpha = {m["model"]: m for m in record["models"]}["openai/alpha"]
        assert alpha["steps"] == 2
        assert alpha["answered"] is True
        observer(_event("failure", {"error": "provider failed"}))
        raise RuntimeError("provider failed")

    monkeypatch.setattr("snodo.review.ask.call_agent_chain", fake)

    assert review_cmd.review_command(
        _args(model=["openai/alpha", "openai/beta"])
    ) == 0

    record = _records(home)[0]
    assert record["status"] == "complete"
    models = {m["model"]: m for m in record["models"]}
    assert models["openai/alpha"]["steps"] == 2
    assert models["openai/alpha"]["answered"] is True
    assert models["openai/beta"]["answered"] is False
    capsys.readouterr()


def test_progress_writes_happen_at_most_once_every_two_seconds(
    repo, home, monkeypatch, capsys,
):
    assert run_record.UPDATE_INTERVAL_SECONDS == 2.0
    interval = 0.2
    monkeypatch.setattr(run_record, "UPDATE_INTERVAL_SECONDS", interval)
    original = review_runs.update_review_run
    writes: list[float] = []

    def spy(*args, **kwargs):
        writes.append(time.monotonic())
        return original(*args, **kwargs)

    monkeypatch.setattr(run_record.review_runs, "update_review_run", spy)

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens,
             observer=None):
        if query.startswith("Below are findings"):
            return _groups_answer(query)
        observer(_event("start"))
        for _ in range(8):
            observer(_event("tool_turn", {"tools": [{"name": "read_file", "arguments": {"path": "a.py"}}]}))
            time.sleep(0.09)
        return _answer(_findings_json())

    monkeypatch.setattr("snodo.review.ask.call_agent_chain", fake)

    assert review_cmd.review_command(_args()) == 0

    assert len(writes) >= 2
    gaps = [later - earlier for earlier, later in zip(writes, writes[1:])]
    assert all(gap >= interval - 0.03 for gap in gaps), gaps
    capsys.readouterr()


def test_end_has_findings_and_each_models_tokens(
    repo, home, monkeypatch, capsys,
):
    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens,
             observer=None):
        if query.startswith("Below are findings"):
            return _groups_answer(query)
        model = models[0]
        if model == "openai/alpha":
            return _answer(_findings_json(1), input_tokens=100, output_tokens=20)
        return _answer(_findings_json(2), input_tokens=50, output_tokens=10)

    monkeypatch.setattr("snodo.review.ask.call_agent_chain", fake)

    assert review_cmd.review_command(
        _args(model=["openai/alpha", "openai/beta"])
    ) == 0

    record = _records(home)[0]
    assert record["status"] == "complete"
    assert record["findings"] == 2
    models = {m["model"]: m for m in record["models"]}
    assert models["openai/alpha"]["answered"] is True
    assert models["openai/alpha"]["input_tokens"] == 100
    assert models["openai/alpha"]["output_tokens"] == 20
    assert models["openai/beta"]["answered"] is True
    assert models["openai/beta"]["input_tokens"] == 50
    assert models["openai/beta"]["output_tokens"] == 10
    capsys.readouterr()


def test_record_ends_complete_with_tokens_when_the_report_cannot_be_written(
    repo, home, monkeypatch, capsys,
):
    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens,
             observer=None):
        if query.startswith("Below are findings"):
            return _groups_answer(query)
        return _answer(_findings_json(), input_tokens=70, output_tokens=15)

    monkeypatch.setattr("snodo.review.ask.call_agent_chain", fake)

    # A directory is not a writable report file, so writing the Markdown fails.
    assert review_cmd.review_command(_args(output=repo[0])) == 4

    record = _records(home)[0]
    assert record["status"] == "complete"
    assert record["findings"] == 1
    model = record["models"][0]
    assert model["answered"] is True
    assert model["input_tokens"] == 70
    assert model["output_tokens"] == 15
    assert "Could not write the report" in capsys.readouterr().err


def test_a_review_in_which_no_model_answered_ends_failed(
    repo, home, monkeypatch, capsys,
):
    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens,
             observer=None):
        return SimpleNamespace(
            result="",
            error="provider failed",
            usage=[{"input_tokens": 12, "output_tokens": 0}],
            trace={},
        )

    monkeypatch.setattr("snodo.review.ask.call_agent_chain", fake)

    assert review_cmd.review_command(_args()) == 4

    record = _records(home)[0]
    assert record["status"] == "failed"
    assert record["findings"] == 0
    model = record["models"][0]
    assert model["answered"] is False
    assert model["input_tokens"] == 12
    capsys.readouterr()


def test_a_review_stopped_with_ctrl_c_ends_failed(
    repo, home, monkeypatch, capsys,
):
    def interrupted(question, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(review_cmd, "ask_models", interrupted)

    with pytest.raises(KeyboardInterrupt):
        review_cmd.review_command(_args())

    record = _records(home)[0]
    assert record["status"] == "failed"
    assert record["findings"] == 0
    assert record["ended_at"]
    capsys.readouterr()


def test_no_change_or_no_key_writes_no_record(repo, home, monkeypatch, capsys):
    root, _base, _head = repo
    _git(root, "checkout", "-q", "main")

    assert review_cmd.review_command(_args()) == 4
    assert _records(home) == []

    _git(root, "checkout", "-q", "feature")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert review_cmd.review_command(_args()) == 4
    assert _records(home) == []
    capsys.readouterr()


def test_output_json_exit_code_and_repository_are_unchanged(
    repo, home, monkeypatch, capsys,
):
    root = repo[0]
    before_status = _git(root, "status", "--porcelain")
    before_files = sorted(
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if "__pycache__" not in path.parts
    )

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens,
             observer=None):
        return _answer(_findings_json(), input_tokens=30, output_tokens=12)

    monkeypatch.setattr("snodo.review.ask.call_agent_chain", fake)

    assert review_cmd.review_command(_args(json=True)) == 0

    data = json.loads(capsys.readouterr().out)
    assert data["schema"] == "snodo.review.v1"
    assert data["finding_count"] == 1
    assert data["tokens"] == 42
    after_files = sorted(
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if "__pycache__" not in path.parts
    )
    assert after_files == before_files
    assert _git(root, "status", "--porcelain") == before_status == ""
    assert not (root / ".snodo").exists()
    assert len(_records(home)) == 1


def test_an_unwritable_record_is_silent_and_the_review_still_runs(
    repo, tmp_path, monkeypatch, capsys,
):
    blocked_home = tmp_path / "blocked-home"
    blocked_home.mkdir()
    (blocked_home / "reviews").write_text("occupied", encoding="utf-8")
    monkeypatch.setenv("SNODO_HOME", str(blocked_home))

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens,
             observer=None):
        return _answer(_findings_json())

    monkeypatch.setattr("snodo.review.ask.call_agent_chain", fake)

    assert review_cmd.review_command(_args()) == 0
    captured = capsys.readouterr()
    assert "The guard is skipped" in captured.out
    assert "record" not in captured.err.lower()
