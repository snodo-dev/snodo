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


def _project(tmp_path, monkeypatch, targets=None):
    monkeypatch.chdir(tmp_path)
    plan_dir = tmp_path / ".snodo" / "plans" / "release"
    plan_dir.mkdir(parents=True, exist_ok=True)
    (tmp_path / ".snodo" / "protocol.yml").write_text(yaml.safe_dump({
        "protocol_id": "test", "name": "Test", "modes": [{"mode_id": "work", "name": "Work"}],
        "validators": [{"validator_id": "check", "validator_type": "test"}], "initial_mode": "work",
        "integrations": targets or [],
    }))
    (plan_dir / "plan.yml").write_text(yaml.safe_dump({"name": "release", "intent": "Ship release", "waves": [{"id": 1, "depends_on": [], "tasks": ["1.1_build"]}]}))
    wave_dir = plan_dir / "wave_1"
    wave_dir.mkdir(exist_ok=True)
    (wave_dir / "1.1_build_task.md").write_text("# Build\n\nImplement the release build.\n")
    (plan_dir / "status.json").write_text('{"tasks": {"1.1_build": "pending"}}')
    monkeypatch.setattr("snodo.trackers.registry.TrackerRegistry", FakeRegistry)


def _target(plugin="memory", name="primary"):
    return {"category": "trackers", "plugin": plugin, "name": name, "settings": {}}


def test_syncs_multiple_configured_targets_and_json_shape(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch, [_target(name="one"), _target(name="two")])
    result = CliRunner().invoke(tracker_cmd.app, ["release"])
    assert result.exit_code == 0, result.output
    assert "memory:one" in result.output and "memory:two" in result.output
    payload = json.loads(CliRunner().invoke(tracker_cmd.app, ["release", "--json"]).stdout)
    assert payload["schema"] == "snodo.tracker_sync.v2"
    assert set(payload) == {"schema", "ok", "plan", "dry_run", "results"}
    assert payload["ok"] and len(payload["results"]) == 2


def test_tracker_selector_plugin_and_named_instance(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch, [_target(name="one"), _target(name="two")])
    plugin = CliRunner().invoke(tracker_cmd.app, ["release", "--tracker", "memory"])
    assert plugin.exit_code == 0 and "memory:one" in plugin.output and "memory:two" in plugin.output
    named = CliRunner().invoke(tracker_cmd.app, ["release", "--tracker", "memory:one"])
    assert named.exit_code == 0 and "memory:one" in named.output and "memory:two" not in named.output
    unknown = CliRunner().invoke(tracker_cmd.app, ["release", "--tracker", "absent"])
    assert unknown.exit_code != 0


def test_no_targets_and_dry_run(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch)
    result = CliRunner().invoke(tracker_cmd.app, ["release"])
    assert result.exit_code and "integrations" in result.output and "snodo plugin install" in result.output
    assert "protocol's integrations section" in result.output
    assert "integrations file (`integrations.yml`) in the snodo home" in result.output
    protocol = tmp_path / ".snodo" / "protocol.yml"
    data = yaml.safe_load(protocol.read_text())
    data["integrations"] = [_target()]
    protocol.write_text(yaml.safe_dump(data))
    result = CliRunner().invoke(tracker_cmd.app, ["release", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert not (tmp_path / ".snodo" / "trackers.json").exists()
    assert not (tmp_path / ".snodo" / "trackers.json.lock").exists()


def test_failed_target_does_not_hide_other_target(tmp_path, monkeypatch):
    from snodo.trackers.base import TrackerError

    class FailingTracker(InMemoryTracker):
        def ensure_item(self, reference, title, parent, status):
            raise TrackerError("service unavailable")

    _project(tmp_path, monkeypatch, [_target("memory", "broken"), _target("other", "healthy")])
    FakeRegistry.entries = {"memory": FailingTracker, "other": InMemoryTracker}
    result = CliRunner().invoke(tracker_cmd.app, ["release"])
    assert result.exit_code != 0
    assert "memory:broken" in result.output and "other:healthy" in result.output
    FakeRegistry.entries = {"memory": InMemoryTracker}


def test_sync_creates_epic_and_wave_then_second_sync_is_unchanged(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch, [_target()])
    first = CliRunner().invoke(tracker_cmd.app, ["release"])
    assert first.exit_code == 0, first.output
    assert "3 created" in first.output
    second = CliRunner().invoke(tracker_cmd.app, ["release"])
    assert second.exit_code == 0, second.output
    assert "3 unchanged" in second.output
    stored = (tmp_path / ".snodo" / "trackers.json").read_text()
    assert "tracker_identity" not in stored


def test_json_output(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch, [_target()])
    result = CliRunner().invoke(tracker_cmd.app, ["release", "--json"])
    payload = json.loads(result.stdout)
    assert payload["schema"] == "snodo.tracker_sync.v2"
    assert payload["ok"] is True and len(payload["results"]) == 1
    target_result = payload["results"][0]["result"]
    assert target_result["created"] == 3
    assert target_result["epic_url"].startswith("memory://")


def test_unknown_plan_is_clear_error(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch, [_target()])
    result = CliRunner().invoke(tracker_cmd.app, ["missing"])
    assert result.exit_code != 0 and "Plan not found: missing" in result.output


def test_failing_item_returns_nonzero_and_redacts_secrets(tmp_path, monkeypatch):
    from snodo.trackers.base import TrackerError

    class FailingTracker(InMemoryTracker):
        def ensure_item(self, reference, title, parent, status):
            raise TrackerError("request failed with secret-token")

    old_entries = FakeRegistry.entries
    try:
        FakeRegistry.entries = {"memory": FailingTracker}
        _project(tmp_path, monkeypatch, [_target()])
        # Secret-like values in target settings must not leak through output.
        protocol = tmp_path / ".snodo" / "protocol.yml"
        data = yaml.safe_load(protocol.read_text())
        data["integrations"][0]["settings"] = {"token": "secret-token"}
        protocol.write_text(yaml.safe_dump(data))
        result = CliRunner().invoke(tracker_cmd.app, ["release"])
        assert result.exit_code != 0
        assert "secret-token" not in result.output
    finally:
        FakeRegistry.entries = old_entries


def test_no_tracker_and_multiple_trackers(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch)
    result = CliRunner().invoke(tracker_cmd.app, ["release"])
    assert result.exit_code != 0 and "snodo plugin install" in result.output
    _project(tmp_path, monkeypatch, [_target("memory", "one"), _target("memory", "two")])
    result = CliRunner().invoke(tracker_cmd.app, ["release"])
    assert result.exit_code == 0 and "memory:one" in result.output and "memory:two" in result.output


def test_dry_run_writes_nothing(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch, [_target()])
    result = CliRunner().invoke(tracker_cmd.app, ["release", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "3 created" in result.output
    assert not (tmp_path / ".snodo" / "trackers.json").exists()
    assert not (tmp_path / ".snodo" / "trackers.json.lock").exists()
