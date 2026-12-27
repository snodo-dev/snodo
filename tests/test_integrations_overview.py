from types import SimpleNamespace

from snodo.mcp import integrations_overview as overview_module


def _registry(status=None, operations=None):
    return SimpleNamespace(
        plugin_status=lambda: status or {},
        plugin_operations=lambda: operations or {},
    )


def _setup(
    monkeypatch,
    targets=(),
    status=None,
    operations=None,
    *,
    intent_targets=(),
    intent_status=None,
    intent_operations=None,
):
    targets_by_category = {
        "trackers": list(targets),
        "intent_sources": list(intent_targets),
    }
    monkeypatch.setattr(
        "snodo.infrastructure.integration_targets.load_integration_targets",
        lambda _root, category: list(targets_by_category.get(category, [])),
    )
    monkeypatch.setattr(
        "snodo.trackers.registry._default_registry",
        _registry(status, operations),
    )
    monkeypatch.setattr(
        "snodo.intent_sources.registry._default_registry",
        _registry(intent_status, intent_operations),
    )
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


def test_intent_sources_category_lists_operation(monkeypatch):
    result = _setup(monkeypatch)
    category_names = [category["name"] for category in result["categories"]]
    assert category_names == ["trackers", "intent_sources"]
    intent_category = result["categories"][1]
    assert [operation["name"] for operation in intent_category["operations"]] == ["pull"]
    assert intent_category["operations"][0]["intended_use"]


def test_intent_source_plugin_reports_declared_operations(monkeypatch):
    result = _setup(
        monkeypatch,
        intent_status={"feeds": {"status": "installed", "error": ""}},
        intent_operations={"feeds": {"pull"}},
    )
    assert result["plugins"] == [
        {"name": "feeds", "status": "installed", "operations": ["pull"], "error": ""}
    ]


def test_intent_source_target_exposes_settings_keys_only(monkeypatch):
    secret = "intent-source-secret"
    result = _setup(
        monkeypatch,
        intent_targets=[
            {
                "plugin": "feeds",
                "name": "primary",
                "enabled": True,
                "settings": {"token": secret, "endpoint": "https://private.example"},
            }
        ],
        intent_status={"feeds": {"status": "installed", "error": ""}},
        intent_operations={"feeds": {"pull"}},
    )
    assert result["targets"] == [
        {
            "plugin": "feeds",
            "name": "primary",
            "enabled": True,
            "settings_keys": ["endpoint", "token"],
        }
    ]
    rendered = repr(result)
    assert secret not in rendered
    assert "private.example" not in rendered
    assert result["problems"] == []


def test_missing_intent_source_plugin_is_flagged(monkeypatch):
    result = _setup(
        monkeypatch,
        intent_targets=[{"plugin": "missing", "name": "primary", "enabled": True, "settings": {}}],
    )
    assert {"type": "missing_plugin", "plugin": "missing", "target": "primary"} in result["problems"]


def test_intent_source_problems_use_intent_source_registry(monkeypatch):
    result = _setup(
        monkeypatch,
        targets=[{"plugin": "github", "name": "main", "enabled": True, "settings": {}}],
        status={"github": {"status": "installed", "error": ""}},
        operations={"github": {"sync"}},
        intent_status={"feeds": {"status": "failed", "error": "ImportError: unavailable"}},
        intent_operations={"feeds": set()},
        intent_targets=[{"plugin": "feeds", "name": "primary", "enabled": True, "settings": {}}],
    )
    assert result["problems"] == [
        {"type": "failed_plugin", "plugin": "feeds", "target": "primary", "error": "ImportError: unavailable"}
    ]


def test_tracker_settings_strip_only_tracker_keys(monkeypatch):
    result = _setup(
        monkeypatch,
        [
            {
                "plugin": "github",
                "name": "main",
                "enabled": True,
                "settings": {
                    "tracker": "github",
                    "tracker_identity": "github:main",
                    "token": "secret",
                },
            }
        ],
        {"github": {"status": "installed", "error": ""}},
        {"github": {"sync"}},
    )
    assert result["targets"] == [
        {"plugin": "github", "name": "main", "enabled": True, "settings_keys": ["token"]}
    ]


def test_tracker_output_is_unchanged_beside_intent_sources(monkeypatch):
    result = _setup(
        monkeypatch,
        targets=[{"plugin": "github", "name": "main", "enabled": True, "settings": {"tracker": "github", "token": "x"}}],
        status={"github": {"status": "installed", "error": ""}},
        operations={"github": {"sync"}},
        intent_targets=[{"plugin": "feeds", "name": "primary", "enabled": True, "settings": {"token": "y"}}],
        intent_status={"feeds": {"status": "installed", "error": ""}},
        intent_operations={"feeds": {"pull"}},
    )
    assert result["plugins"] == [
        {"name": "github", "status": "installed", "operations": ["sync"], "error": ""},
        {"name": "feeds", "status": "installed", "operations": ["pull"], "error": ""},
    ]
    assert result["targets"] == [
        {"plugin": "github", "name": "main", "enabled": True, "settings_keys": ["token"]},
        {"plugin": "feeds", "name": "primary", "enabled": True, "settings_keys": ["token"]},
    ]
    assert result["problems"] == []
