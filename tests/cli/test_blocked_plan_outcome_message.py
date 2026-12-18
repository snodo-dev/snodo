import subprocess

from snodo.cli.commands.plan_delivery import print_blocked_plan_outcome


def _git(path, *args):
    return subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True, text=True).stdout.strip()


def _repo(path):
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "Test")
    (path / "file").write_text("base\n")
    _git(path, "add", "file")
    _git(path, "commit", "-m", "base")
    _git(path, "branch", "integration")
    return _git(path, "rev-parse", "HEAD")


def test_blocked_plan_reports_delivery_per_wave(tmp_path, monkeypatch, capsys):
    _repo(tmp_path)
    _git(tmp_path, "checkout", "integration")
    (tmp_path / "file").write_text("wave one\n")
    _git(tmp_path, "commit", "-am", "task wave-one-task")
    wave_one = _git(tmp_path, "rev-parse", "HEAD")
    _git(tmp_path, "checkout", "main")
    _git(tmp_path, "merge", "--ff-only", wave_one)
    _git(tmp_path, "checkout", "integration")
    (tmp_path / "file").write_text("wave two\n")
    _git(tmp_path, "commit", "-am", "task wave-two-task")
    monkeypatch.delenv("SNODO_QUEUE_INTEGRATION_BRANCH", raising=False)

    print_blocked_plan_outcome(tmp_path, "p", {"waves": [
        {"id": "1", "tasks": ["wave-one-task"]},
        {"id": "2", "tasks": ["wave-two-task"]},
    ]}, {"blocked": "blocked", "wave-one-task": "completed", "wave-two-task": "completed"}, "integration")
    output = capsys.readouterr().out
    assert "delivered to the base branch: 1" in output
    assert "not delivered: 2" in output


def test_blocked_plan_reports_queue_held_waves(tmp_path, monkeypatch, capsys):
    _repo(tmp_path)
    monkeypatch.setenv("SNODO_QUEUE_INTEGRATION_BRANCH", "queue/integration")
    print_blocked_plan_outcome(tmp_path, "p", {"waves": [{"id": "1", "tasks": ["done"]}]},
                               {"blocked": "blocked", "done": "completed"}, "integration")
    output = capsys.readouterr().out
    assert "held on the integration branch until the queue succeeds" in output


def test_blocked_plan_judges_delivery_against_pinned_base_not_checked_out(tmp_path, monkeypatch, capsys):
    _repo(tmp_path)
    _git(tmp_path, "branch", "release")
    _git(tmp_path, "checkout", "integration")
    (tmp_path / "file").write_text("wave one\n")
    _git(tmp_path, "commit", "-am", "task wave-one-task")
    wave_one = _git(tmp_path, "rev-parse", "HEAD")
    _git(tmp_path, "checkout", "release")
    _git(tmp_path, "merge", "--ff-only", wave_one)
    _git(tmp_path, "checkout", "integration")
    (tmp_path / "file").write_text("wave two\n")
    _git(tmp_path, "commit", "-am", "task wave-two-task")
    _git(tmp_path, "checkout", "main")
    monkeypatch.delenv("SNODO_QUEUE_INTEGRATION_BRANCH", raising=False)
    monkeypatch.setenv("SNODO_BASE_BRANCH", "release")

    print_blocked_plan_outcome(tmp_path, "p", {"waves": [
        {"id": "1", "tasks": ["wave-one-task"]},
        {"id": "2", "tasks": ["wave-two-task"]},
    ]}, {"blocked": "blocked", "wave-one-task": "completed", "wave-two-task": "completed"}, "integration")
    output = capsys.readouterr().out
    assert "delivered to the base branch: 1" in output
    assert "not delivered: 2" in output
