"""Task diff uses the base recorded for the task's plan unless pinned."""

import json
import subprocess

from snodo.cli.commands.task_diff import task_diff


def _git(root, *args):
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True,
    ).stdout.strip()


def _repo_with_task(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    (root / "base.txt").write_text("base\n")
    _git(root, "add", "base.txt")
    _git(root, "commit", "-m", "base")
    main_sha = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-b", "release")
    (root / "release.txt").write_text("release\n")
    _git(root, "add", "release.txt")
    _git(root, "commit", "-m", "release")
    release_sha = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "main")
    _git(root, "checkout", "-b", "task/t1", "release")
    (root / "change.txt").write_text("changed\n")
    _git(root, "add", "change.txt")
    _git(root, "commit", "-m", "task change")
    _git(root, "checkout", "main")
    return root, main_sha, release_sha


def _write_plan(root, plan="example", task_id="t1", base=None, key="base_branch"):
    status = {"tasks": {task_id: {"status": "blocked"}}}
    if base is not None:
        status["integration"] = {
            "branch": f"plan/{plan}/integration", "base_sha": base, key: base,
        }
    path = root / ".snodo" / "plans" / plan / "status.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(status))


def _diff(root, task_id="t1"):
    return task_diff(
        str(root), task_id, {"branch": "task/t1"}, {"validator_results": []}, 0,
    )


def test_task_diff_uses_recorded_plan_base(tmp_path, monkeypatch):
    monkeypatch.delenv("SNODO_BASE_BRANCH", raising=False)
    root, _main_sha, _release_sha = _repo_with_task(tmp_path)
    _write_plan(root, base="release")
    payload = _diff(root)
    assert payload["message"] is None
    assert payload["base"] == "release"
    assert "change.txt" in payload["patch"]
    assert "release.txt" not in payload["patch"]


def test_task_diff_environment_pin_wins_over_recorded_base(tmp_path, monkeypatch):
    root, _main_sha, _release_sha = _repo_with_task(tmp_path)
    _write_plan(root, base="release")
    monkeypatch.setenv("SNODO_BASE_BRANCH", "main")
    payload = _diff(root)
    assert payload["message"] is None
    assert payload["base"] == "main"
    assert "release.txt" in payload["patch"]
    assert "change.txt" in payload["patch"]


def test_task_diff_without_record_keeps_default_base(tmp_path, monkeypatch):
    monkeypatch.delenv("SNODO_BASE_BRANCH", raising=False)
    root, _main_sha, _release_sha = _repo_with_task(tmp_path)
    _write_plan(root, base=None)
    payload = _diff(root)
    assert payload["message"] is None
    assert payload["base"] == "main"
    assert "release.txt" in payload["patch"]
    assert "change.txt" in payload["patch"]


def test_task_diff_uses_recorded_commit_base(tmp_path, monkeypatch):
    monkeypatch.delenv("SNODO_BASE_BRANCH", raising=False)
    root, _main_sha, release_sha = _repo_with_task(tmp_path)
    _write_plan(root, base=release_sha)
    payload = _diff(root)
    assert payload["message"] is None
    assert payload["base"] == release_sha
    assert "change.txt" in payload["patch"]
    assert "release.txt" not in payload["patch"]


def test_task_diff_uses_queue_recorded_base(tmp_path, monkeypatch):
    monkeypatch.delenv("SNODO_BASE_BRANCH", raising=False)
    root, _main_sha, _release_sha = _repo_with_task(tmp_path)
    _write_plan(root, base=None)
    (root / ".snodo" / "queues.json").write_text(json.dumps({
        "queues": {"default": ["example"]},
    }))
    queue_record = root / ".snodo" / "queue-integration" / "default.json"
    queue_record.parent.mkdir(parents=True)
    queue_record.write_text(json.dumps({
        "branch": "queue/default/integration",
        "base_sha": "0" * 40,
        "base_branch": "release",
    }))
    payload = _diff(root)
    assert payload["message"] is None
    assert payload["base"] == "release"
    assert "change.txt" in payload["patch"]
    assert "release.txt" not in payload["patch"]
