"""Tests for the shared extension status aggregation."""

from snodo.mcp import plugin_status


def test_extension_plugin_status_aggregates_all_groups(monkeypatch):
    from snodo.predicates.registry import _default_registry as predicates
    from snodo.providers.registry import provider_plugin_status
    from snodo.validators.registry import _default_registry as validators
    from snodo.validators.tool_registry import _default_registry as validator_tools

    monkeypatch.setattr("snodo.providers.registry.provider_plugin_status", lambda: {"good": {"status": "installed", "error": ""}})
    monkeypatch.setattr(validators, "plugin_status", lambda: {"bad": {"status": "failed", "error": "ImportError"}})
    monkeypatch.setattr(validator_tools, "plugin_status", lambda: {"*": {"status": "failed", "error": "discovery failed"}})
    monkeypatch.setattr(predicates, "plugin_status", lambda: {"<discovery>": {"status": "failed", "error": "predicate discovery failed"}})
    monkeypatch.setattr("snodo.coders.coder_plugin_status", lambda: {})

    result = plugin_status.extension_plugin_status()

    assert set(result) == {
        "snodo.providers", "snodo.validators", "snodo.validator_tools",
        "snodo.predicates", "snodo.coders",
    }
    assert result["snodo.providers"]["good"]["status"] == "installed"
    assert result["snodo.validators"]["bad"]["status"] == "failed"
    assert result["snodo.validator_tools"]["<discovery>"]["error"] == "discovery failed"
    assert result["snodo.predicates"]["<discovery>"]["error"] == "predicate discovery failed"
