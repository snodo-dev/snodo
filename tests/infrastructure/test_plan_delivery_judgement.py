import subprocess

from snodo.infrastructure.plan_delivery_judgement import (
    completed_wave_delivery_message,
    judge_completed_plan_waves,
)


def _git(path, *args):
    return subprocess.run(
        ["git", "-C", str(path), *args],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


def _repo(path):
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "Test")
    (path / "file").write_text("base\n")
    _git(path, "add", "file")
    _git(path, "commit", "-m", "base")
    _git(path, "branch", "integration")
    return _git(path, "rev-parse", "HEAD")


def test_waves_without_task_names_in_commits_are_delivered_when_integration_is_on_base(
    tmp_path, monkeypatch,
):
    _repo(tmp_path)
    monkeypatch.delenv("SNODO_QUEUE_INTEGRATION_BRANCH", raising=False)
    _git(tmp_path, "checkout", "integration")
    (tmp_path / "file").write_text("wave one\n")
    _git(tmp_path, "commit", "-am", "Fixes #2520: record repeated-task current code")
    (tmp_path / "file").write_text("wave two\n")
    _git(tmp_path, "commit", "-am", "more work without a task name")
    _git(tmp_path, "checkout", "main")
    _git(tmp_path, "merge", "--ff-only", "integration")

    plan_data = {"waves": [
        {"id": "1", "tasks": ["wave-one-task"]},
        {"id": "2", "tasks": ["wave-two-task"]},
    ]}

    message = completed_wave_delivery_message(
        tmp_path, plan_data, ["1", "2"], "integration",
    )

    assert "delivered to the base branch: 1, 2" in message
    assert "not delivered: none" in message
    assert "could not be determined" not in message
    assert judge_completed_plan_waves(
        tmp_path, plan_data, ["1", "2"], "integration",
    ) == (["1", "2"], [], [])


def test_wave_only_on_integration_branch_is_not_delivered(tmp_path, monkeypatch):
    _repo(tmp_path)
    monkeypatch.delenv("SNODO_QUEUE_INTEGRATION_BRANCH", raising=False)
    _git(tmp_path, "checkout", "integration")
    (tmp_path / "file").write_text("wave one\n")
    _git(tmp_path, "commit", "-am", "task wave-one-task")
    wave_one = _git(tmp_path, "rev-parse", "HEAD")
    _git(tmp_path, "checkout", "main")
    _git(tmp_path, "merge", "--ff-only", wave_one)
    _git(tmp_path, "checkout", "integration")
    (tmp_path / "file").write_text("wave two\n")
    _git(tmp_path, "commit", "-am", "task wave-two-task")

    plan_data = {"waves": [
        {"id": "1", "tasks": ["wave-one-task"]},
        {"id": "2", "tasks": ["wave-two-task"]},
    ]}

    message = completed_wave_delivery_message(
        tmp_path, plan_data, ["1", "2"], "integration",
    )

    assert "delivered to the base branch: 1" in message
    assert "not delivered: 2" in message
    assert "could not be determined" not in message


def test_unrecognisable_wave_on_unmerged_integration_is_undetermined(
    tmp_path, monkeypatch,
):
    _repo(tmp_path)
    monkeypatch.delenv("SNODO_QUEUE_INTEGRATION_BRANCH", raising=False)
    _git(tmp_path, "checkout", "integration")
    (tmp_path / "file").write_text("wave one\n")
    _git(tmp_path, "commit", "-am", "Fixes #2520: record repeated-task current code")

    plan_data = {"waves": [
        {"id": "1", "tasks": ["wave-one-task"]},
    ]}

    message = completed_wave_delivery_message(
        tmp_path, plan_data, ["1"], "integration",
    )

    assert "not delivered: none" in message
    assert "could not be determined: 1" in message


def test_missing_integration_branch_is_undetermined(tmp_path, monkeypatch):
    _repo(tmp_path)
    monkeypatch.delenv("SNODO_QUEUE_INTEGRATION_BRANCH", raising=False)
    plan_data = {"waves": [
        {"id": "1", "tasks": ["wave-one-task"]},
        {"id": "2", "tasks": ["wave-two-task"]},
    ]}

    message = completed_wave_delivery_message(
        tmp_path, plan_data, ["1", "2"], "does-not-exist",
    )

    assert "delivered to the base branch: none" in message
    assert "not delivered: none" in message
    assert "could not be determined: 1, 2" in message


def test_queue_held_message_is_unchanged(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_QUEUE_INTEGRATION_BRANCH", "queue/integration")
    message = completed_wave_delivery_message(
        tmp_path, {"waves": [{"id": "1", "tasks": ["done"]}]}, ["1"], "integration",
    )
    assert message == "held on the integration branch until the queue succeeds"
