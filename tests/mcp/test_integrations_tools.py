from __future__ import annotations

import pytest

from snodo.mcp.integration_handlers import IntegrationToolHandler


def test_integrations_list_with_and_without_targets(tmp_path, monkeypatch):
    from snodo.mcp import integrations_overview as overview_module

    overview = {
        "targets": [
            {"plugin": "jira", "name": "one", "enabled": True},
            {"plugin": "linear", "name": "two", "enabled": True},
        ],
        "categories": [], "plugins": [], "problems": [],
    }
    monkeypatch.setattr(overview_module, "integrations_overview", lambda _root: dict(overview))
    handler = IntegrationToolHandler(str(tmp_path))
    assert len(handler.handle_integrations_list({})["targets"]) == 2
    assert [target["plugin"] for target in handler.handle_integrations_list({"targets": ["jira:one"]})["targets"]] == ["jira"]


def test_integrations_run_syncs_each_selected_target(tmp_path, monkeypatch):
    from snodo.mcp import tracker_sync

    calls = []

    def sync(root, plan, dry_run=False, selector=None):
        calls.append((plan, dry_run, selector))
        return {"ok": True, "results": [{"plugin": selector, "name": "target", "ok": True}]}

    monkeypatch.setattr(tracker_sync, "sync_trackers", sync)
    result = IntegrationToolHandler(str(tmp_path)).handle_integrations_run({
        "category": "trackers", "operation": "sync",
        "targets": ["jira:one", "linear:two"],
        "arguments": {"plan": "release", "dry_run": True},
    })
    assert result["ok"] is True
    assert len(result["results"]) == 2
    assert calls == [("release", True, "jira:one"), ("release", True, "linear:two")]


def test_integrations_run_without_selector_reports_all_targets(tmp_path, monkeypatch):
    from snodo.mcp import tracker_sync

    calls = []

    def sync(root, plan, dry_run=False, selector=None):
        calls.append(selector)
        return {"ok": True, "results": [
            {"plugin": "jira", "name": "one", "ok": True},
            {"plugin": "linear", "name": "two", "ok": True},
        ]}

    monkeypatch.setattr(tracker_sync, "sync_trackers", sync)
    result = IntegrationToolHandler(str(tmp_path)).handle_integrations_run({
        "category": "trackers", "operation": "sync", "arguments": {"plan": "release"},
    })
    assert len(result["results"]) == 2
    assert calls == [None]


def test_integrations_run_refuses_unknown_category_or_operation(tmp_path):
    handler = IntegrationToolHandler(str(tmp_path))
    with pytest.raises(Exception, match="known categories: trackers"):
        handler.handle_integrations_run({"category": "unknown", "operation": "sync"})
    with pytest.raises(Exception, match="known operations: sync"):
        handler.handle_integrations_run({"category": "trackers", "operation": "unknown"})


def test_integrations_run_is_not_granted_to_read_only_mode():
    from snodo.protocols.capabilities import MODE_TOOL_MAP

    assert "integrations_run" in MODE_TOOL_MAP["plan"]
    assert "integrations_run" not in MODE_TOOL_MAP["read"]
    assert "integrations_run" not in MODE_TOOL_MAP["edit"]
