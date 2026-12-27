from __future__ import annotations

import pytest

from snodo.mcp.integration_handlers import IntegrationToolHandler


def test_integration_list_with_and_without_targets(tmp_path, monkeypatch):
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
    assert len(handler.handle_integration_list({})["targets"]) == 2
    assert [target["plugin"] for target in handler.handle_integration_list({"targets": ["jira:one"]})["targets"]] == ["jira"]


def test_integration_run_syncs_each_selected_target(tmp_path, monkeypatch):
    from snodo.mcp import tracker_sync

    calls = []

    def sync(root, plan, dry_run=False, selector=None):
        calls.append((plan, dry_run, selector))
        return {"ok": True, "results": [{"plugin": selector, "name": "target", "ok": True}]}

    monkeypatch.setattr(tracker_sync, "sync_trackers", sync)
    result = IntegrationToolHandler(str(tmp_path)).handle_integration_run({
        "category": "trackers", "operation": "sync",
        "targets": ["jira:one", "linear:two"],
        "arguments": {"plan": "release", "dry_run": True},
    })
    assert result["ok"] is True
    assert len(result["results"]) == 2
    assert calls == [("release", True, "jira:one"), ("release", True, "linear:two")]


def test_integration_run_without_selector_reports_all_targets(tmp_path, monkeypatch):
    from snodo.mcp import tracker_sync

    calls = []

    def sync(root, plan, dry_run=False, selector=None):
        calls.append(selector)
        return {"ok": True, "results": [
            {"plugin": "jira", "name": "one", "ok": True},
            {"plugin": "linear", "name": "two", "ok": True},
        ]}

    monkeypatch.setattr(tracker_sync, "sync_trackers", sync)
    result = IntegrationToolHandler(str(tmp_path)).handle_integration_run({
        "category": "trackers", "operation": "sync", "arguments": {"plan": "release"},
    })
    assert len(result["results"]) == 2
    assert calls == [None]


def test_integration_run_refuses_unknown_category_or_operation(tmp_path):
    handler = IntegrationToolHandler(str(tmp_path))
    with pytest.raises(Exception, match="known categories: trackers"):
        handler.handle_integration_run({"category": "unknown", "operation": "sync"})
    with pytest.raises(Exception, match="known operations: sync"):
        handler.handle_integration_run({"category": "trackers", "operation": "unknown"})


def test_integration_run_is_not_granted_to_read_only_mode():
    from snodo.protocols.capabilities import MODE_TOOL_MAP

    assert "integration_run" in MODE_TOOL_MAP["plan"]
    assert "integration_run" not in MODE_TOOL_MAP["read"]
    assert "integration_run" not in MODE_TOOL_MAP["edit"]


def _intent_project(tmp_path, monkeypatch, targets):
    import yaml

    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    root = tmp_path / "project"
    (root / ".snodo").mkdir(parents=True)
    protocol = {
        "protocol_id": "integration_run_pull_test",
        "name": "Integration Run Pull Test",
        "initial_mode": "producer",
        "modes": [
            {
                "mode_id": "producer",
                "name": "Producer",
                "tools": ["plan"],
                "validators": ["quality"],
            }
        ],
        "validators": [
            {
                "validator_id": "quality",
                "validator_type": "quality",
                "tooling": {"test_command": "true"},
                "criteria": ["works"],
            }
        ],
        "integrations": targets,
    }
    (root / ".snodo" / "protocol.yml").write_text(yaml.safe_dump(protocol))
    return root


def _install_intent_source(monkeypatch, source_class):
    class FakeRegistry:
        def discover_plugins(self):
            pass

        def lookup(self, name):
            if name == "fake":
                return source_class
            raise ValueError(f"Unknown intent source {name!r}")

    monkeypatch.setattr("snodo.intent_sources.registry.IntentSourceRegistry", FakeRegistry)


def _fake_source(items, limits):
    from snodo.intent_sources import IntentSource

    class FakeSource(IntentSource):
        def list_items(self, limit):
            limits.append(limit)
            return list(items)

    return FakeSource


def _intent_item(external_id="1", title="Title", body="Body"):
    from snodo.intent_sources import SourceItem

    return SourceItem(
        external_id=external_id,
        title=title,
        body=body,
        url=f"https://example.test/items/{external_id}",
        updated_at="2026-12-27T10:00:00+00:00",
        author="alice",
        author_role="author",
    )


def test_integration_run_pulls_intents_with_fake_plugin(tmp_path, monkeypatch):
    from snodo.infrastructure.intent_store import IntentStore

    limits = []
    root = _intent_project(
        tmp_path,
        monkeypatch,
        [{
            "category": "intent_sources",
            "plugin": "fake",
            "name": "one",
            "settings": {},
        }],
    )
    _install_intent_source(
        monkeypatch,
        _fake_source(
            [_intent_item("1", "First", "Body one"), _intent_item("2", "Second", "")],
            limits,
        ),
    )

    result = IntegrationToolHandler(str(root)).handle_integration_run({
        "category": "intent_sources",
        "operation": "pull",
        "targets": ["fake:one"],
        "arguments": {"limit": 7},
    })

    assert result["ok"] is True
    assert len(result["results"]) == 1
    entry = result["results"][0]
    assert entry["plugin"] == "fake"
    assert entry["name"] == "one"
    assert entry["result"]["schema"] == "snodo.intent_pull.v1"
    assert entry["result"]["fetched"] == 2
    assert entry["result"]["recorded"] == 2
    assert entry["result"]["dry_run"] is False
    assert len(entry["result"]["intent_ids"]) == 2
    assert limits == [7]
    assert len(IntentStore(root).list()) == 2


def test_integration_run_pull_dry_run_writes_nothing(tmp_path, monkeypatch):
    limits = []
    root = _intent_project(
        tmp_path,
        monkeypatch,
        [{
            "category": "intent_sources",
            "plugin": "fake",
            "name": "one",
            "settings": {},
        }],
    )
    _install_intent_source(
        monkeypatch,
        _fake_source([_intent_item("1", "First", "Body")], limits),
    )

    result = IntegrationToolHandler(str(root)).handle_integration_run({
        "category": "intent_sources",
        "operation": "pull",
        "arguments": {"dry_run": True},
    })

    assert result["ok"] is True
    payload = result["results"][0]["result"]
    assert payload["dry_run"] is True
    assert payload["fetched"] == 1
    assert payload["recorded"] == 1
    assert payload["intent_ids"] == []
    assert limits == [50]
    assert not (root / ".snodo" / "intents").exists()


@pytest.mark.parametrize("limit", [0, 101, "10", True])
def test_integration_run_pull_rejects_bad_limit(tmp_path, limit):
    handler = IntegrationToolHandler(str(tmp_path))
    with pytest.raises(Exception, match="arguments.limit must be an integer from 1 to 100"):
        handler.handle_integration_run({
            "category": "intent_sources",
            "operation": "pull",
            "arguments": {"limit": limit},
        })


def test_integration_run_pull_rejects_unknown_argument(tmp_path):
    handler = IntegrationToolHandler(str(tmp_path))
    with pytest.raises(Exception, match="does not accept arguments: plan"):
        handler.handle_integration_run({
            "category": "intent_sources",
            "operation": "pull",
            "arguments": {"plan": "release"},
        })
