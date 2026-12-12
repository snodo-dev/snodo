from types import SimpleNamespace

from snodo.mcp import integrations_overview as overview_module


def _setup(monkeypatch, targets=(), status=None, operations=None):
    monkeypatch.setattr(
        "snodo.infrastructure.integration_targets.load_integration_targets",
        lambda _root, _category: list(targets),
    )
    registry = SimpleNamespace(
        plugin_status=lambda: status or {},
        plugin_operations=lambda: operations or {},
    )
    monkeypatch.setattr("snodo.trackers.registry._default_registry", registry)
    return overview_module.integrations_overview("project")


def test_no_targets_returns_empty_target_list(monkeypatch):
    result = _setup(monkeypatch)
    assert result["targets"] == []
    assert result["problems"] == []


def test_configured_target_with_installed_plugin(monkeypatch):
    result = _setup(
        monkeypatch,
        [{"plugin": "github", "name": "main", "enabled": True, "settings": {}}],
        {"github": {"status": "installed", "error": ""}},
        {"github": {"sync"}},
    )
    assert result["targets"] == [{"plugin": "github", "name": "main", "enabled": True, "settings_keys": []}]
    assert result["problems"] == []


def test_missing_configured_plugin_is_flagged(monkeypatch):
    result = _setup(monkeypatch, [{"plugin": "missing", "name": "main", "enabled": True, "settings": {}}])
    assert {"type": "missing_plugin", "plugin": "missing", "target": "main"} in result["problems"]


def test_installed_unused_plugin_is_informational(monkeypatch):
    result = _setup(monkeypatch, status={"unused": {"status": "installed", "error": ""}}, operations={"unused": {"sync"}})
    assert {"type": "unused_plugin", "plugin": "unused", "informational": True} in result["problems"]
    assert result["plugins"][0]["operations"] == ["sync"]


def test_failed_plugin_includes_load_error(monkeypatch):
    result = _setup(
        monkeypatch,
        [{"plugin": "broken", "name": "main", "enabled": True, "settings": {}}],
        {"broken": {"status": "failed", "error": "ImportError: unavailable"}},
        {"broken": set()},
    )
    assert result["plugins"][0]["error"] == "ImportError: unavailable"
    assert {"type": "failed_plugin", "plugin": "broken", "target": "main", "error": "ImportError: unavailable"} in result["problems"]


def test_settings_values_never_appear_in_output(monkeypatch):
    secret = "super-secret-token"
    result = _setup(
        monkeypatch,
        [{"plugin": "github", "name": "main", "enabled": True, "settings": {"token": secret, "endpoint": "https://private.example"}}],
    )
    rendered = repr(result)
    assert secret not in rendered
    assert "private.example" not in rendered
    assert result["targets"][0]["settings_keys"] == ["endpoint", "token"]
