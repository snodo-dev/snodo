import json

import yaml
from typer.testing import CliRunner

from snodo.cli.commands import tracker_cmd
from snodo.trackers.memory import InMemoryTracker


class FakeRegistry:
    entries = {"memory": InMemoryTracker}

    def __init__(self):
        self._trackers = self.entries.copy()

    def discover_plugins(self):
        pass

    def lookup(self, name):
        if name not in self._trackers:
            from snodo.trackers.base import TrackerError

            raise TrackerError(f"Unknown tracker '{name}'. Install its plugin")
        return self._trackers[name]


def _project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    plan_dir = tmp_path / ".snodo" / "plans" / "release"
    plan_dir.mkdir(parents=True)
    (tmp_path / ".snodo" / "protocol.yml").write_text(
        yaml.safe_dump(
            {"metadata": {"memory": {"project": "demo", "token": "secret-token"}}}
        )
    )
    (plan_dir / "plan.yml").write_text(
        yaml.safe_dump(
            {
                "name": "release",
                "intent": "Ship release",
                "waves": [{"id": 1, "depends_on": [], "tasks": ["1.1_build"]}],
            }
        )
    )
    wave_dir = plan_dir / "wave_1"
    wave_dir.mkdir()
    (wave_dir / "1.1_build_task.md").write_text(
        "# Build\n\nImplement the release build.\n"
    )
    (plan_dir / "status.json").write_text('{"tasks": {"1.1_build": "pending"}}')
    monkeypatch.setattr(tracker_cmd, "TrackerRegistry", FakeRegistry)


def test_sync_creates_epic_and_wave_then_second_sync_is_unchanged(
    tmp_path, monkeypatch
):
    _project(tmp_path, monkeypatch)
    first = CliRunner().invoke(tracker_cmd.app, ["release"])
    assert first.exit_code == 0, first.output
    assert "3 created" in first.stdout
    second = CliRunner().invoke(tracker_cmd.app, ["release"])
    assert second.exit_code == 0, second.output
    assert "3 unchanged" in second.stdout
    stored = (tmp_path / ".snodo" / "trackers.json").read_text()
    assert "secret-token" not in stored and "tracker_identity" not in stored


def test_dry_run_writes_nothing(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch)
    result = CliRunner().invoke(tracker_cmd.app, ["release", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "3 created" in result.stdout
    assert not (tmp_path / ".snodo" / "trackers.json").exists()
    assert not (tmp_path / ".snodo" / "trackers.json.lock").exists()


def test_json_output(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch)
    result = CliRunner().invoke(tracker_cmd.app, ["release", "--json"])
    payload = json.loads(result.stdout)
    assert payload["schema"] == "snodo.tracker_sync.v1"
    assert payload["ok"] is True and payload["created"] == 3
    assert payload["epic_url"].startswith("memory://")
    assert "secret-token" not in result.stdout


def test_no_tracker_and_multiple_trackers(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch)
    FakeRegistry.entries = {}
    result = CliRunner().invoke(tracker_cmd.app, ["release"])
    assert result.exit_code != 0 and "snodo plugins install" in result.output
    FakeRegistry.entries = {"one": InMemoryTracker, "two": InMemoryTracker}
    result = CliRunner().invoke(tracker_cmd.app, ["release"])
    assert result.exit_code != 0 and "--tracker" in result.output
    FakeRegistry.entries = {"memory": InMemoryTracker}


def test_unknown_plan_is_clear_error(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch)
    result = CliRunner().invoke(tracker_cmd.app, ["missing"])
    assert result.exit_code != 0 and "Plan not found: missing" in result.output


def test_failing_item_returns_nonzero_and_redacts_secrets(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch)
    from snodo.trackers.base import TrackerError

    class FailingTracker(InMemoryTracker):
        def ensure_item(self, reference, title, parent, status):
            raise TrackerError("request failed with secret-token")

    FakeRegistry.entries = {"memory": FailingTracker}
    result = CliRunner().invoke(tracker_cmd.app, ["release"])
    assert result.exit_code != 0
    assert "[REDACTED]" in result.output
    assert "secret-token" not in result.output
    FakeRegistry.entries = {"memory": InMemoryTracker}
