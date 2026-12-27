"""Intent pull behaviour with a fake intent source and a temporary project."""

from __future__ import annotations

from datetime import datetime

import yaml
from jsonschema import Draft202012Validator

from snodo.infrastructure.intent_store import MAX_INTENT_TEXT_LENGTH, IntentStore
from snodo.intent_sources import IntentSource, IntentSourceError, SourceItem
from snodo.integrations.contracts import get_operation
from snodo.mcp import intent_pull


def _source_class(items, limits=None, error=None):
    class FakeSource(IntentSource):
        def list_items(self, limit: int) -> list[SourceItem]:
            if limits is not None:
                limits.append(limit)
            if error is not None:
                raise error
            return list(items)

    return FakeSource


class SecretFailingSource(IntentSource):
    def list_items(self, limit: int) -> list[SourceItem]:
        raise IntentSourceError(f"connection failed: {self.config.get('token')}")


def _install_registry(monkeypatch, sources):
    class FakeRegistry:
        def discover_plugins(self):
            pass

        def lookup(self, name):
            if name in sources:
                return sources[name]
            raise IntentSourceError(f"Unknown intent source '{name}'.")

    monkeypatch.setattr(
        "snodo.intent_sources.registry.IntentSourceRegistry", FakeRegistry
    )


def _project(tmp_path, monkeypatch, targets):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    root = tmp_path / "project"
    (root / ".snodo").mkdir(parents=True)
    protocol = {
        "protocol_id": "intent_pull_test",
        "name": "Intent Pull Test",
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


def _target(plugin="fake", name="one", **settings):
    return {
        "category": "intent_sources",
        "plugin": plugin,
        "name": name,
        "settings": settings,
    }


def _item(external_id="1", title="Title", body="Body", **overrides):
    values = {
        "external_id": external_id,
        "title": title,
        "body": body,
        "url": f"https://example.test/items/{external_id}",
        "updated_at": "2026-12-27T10:00:00+00:00",
        "author": "alice",
        "author_role": "author",
    }
    values.update(overrides)
    return SourceItem(**values)


def _payload(result, name="one"):
    entry = next(row for row in result["results"] if row["name"] == name)
    return entry["result"]


def _validate(payload):
    schema = get_operation("intent_sources", "pull").result_schema
    Draft202012Validator(schema).validate(payload)


def test_new_items_are_recorded_with_source_block(tmp_path, monkeypatch):
    items = [_item("1", "First", "Body one"), _item("2", "Second", "")]
    root = _project(tmp_path, monkeypatch, [_target()])
    _install_registry(monkeypatch, {"fake": _source_class(items)})

    result = intent_pull.pull_intents(root)

    assert result["ok"] is True
    payload = _payload(result)
    _validate(payload)
    assert payload["schema"] == "snodo.intent_pull.v1"
    assert payload["fetched"] == 2
    assert payload["recorded"] == 2
    assert payload["superseded"] == 0
    assert payload["unchanged"] == 0
    assert payload["failed"] == 0
    assert payload["failures"] == []
    assert len(payload["intent_ids"]) == 2

    records = {record["source"]["external_id"]: record for record in IntentStore(root).list()}
    first = records["1"]
    assert first["text"] == "First\n\nBody one"
    assert first["source"]["service"] == "fake"
    assert first["source"]["target"] == "one"
    assert first["source"]["url"] == "https://example.test/items/1"
    assert first["source"]["author"] == "alice"
    assert first["source"]["author_role"] == "author"
    assert datetime.fromisoformat(first["source"]["fetched_at"]).tzinfo is not None
    assert records["2"]["text"] == "Second"


def test_repeated_pull_records_nothing_new(tmp_path, monkeypatch):
    items = [_item("1", "First", "Body"), _item("2", "Second", "Body")]
    root = _project(tmp_path, monkeypatch, [_target()])
    _install_registry(monkeypatch, {"fake": _source_class(items)})

    first = intent_pull.pull_intents(root)
    assert first["ok"] is True
    second = intent_pull.pull_intents(root)

    payload = _payload(second)
    _validate(payload)
    assert payload["fetched"] == 2
    assert payload["recorded"] == 0
    assert payload["superseded"] == 0
    assert payload["unchanged"] == 2
    assert payload["intent_ids"] == []
    assert len(IntentStore(root).list()) == 2


def test_changed_item_supersedes_earlier_intent(tmp_path, monkeypatch):
    items = [_item("7", "Issue", "Original body")]
    root = _project(tmp_path, monkeypatch, [_target()])
    _install_registry(monkeypatch, {"fake": _source_class(items)})

    first = intent_pull.pull_intents(root)
    old_id = _payload(first)["intent_ids"][0]
    items[0] = _item("7", "Issue", "Changed body")
    second = intent_pull.pull_intents(root)

    payload = _payload(second)
    _validate(payload)
    assert payload["recorded"] == 0
    assert payload["superseded"] == 1
    assert payload["unchanged"] == 0
    assert len(payload["intent_ids"]) == 1
    new_id = payload["intent_ids"][0]
    assert new_id != old_id
    store = IntentStore(root)
    assert store.get(old_id)["text"] == "Issue\n\nOriginal body"
    new_record = store.get(new_id)
    assert new_record["text"] == "Issue\n\nChanged body"
    assert new_record["supersedes"] == old_id
    assert store.find_by_source("fake", "one", "7")["id"] == new_id


def test_long_body_is_truncated_with_marker(tmp_path, monkeypatch):
    items = [_item("1", "Long issue", "x" * (MAX_INTENT_TEXT_LENGTH + 500))]
    root = _project(tmp_path, monkeypatch, [_target()])
    _install_registry(monkeypatch, {"fake": _source_class(items)})

    result = intent_pull.pull_intents(root)

    assert result["ok"] is True
    record = IntentStore(root).list()[0]
    assert len(record["text"]) == MAX_INTENT_TEXT_LENGTH
    assert record["text"].endswith("\n[truncated]")
    assert record["text"].startswith("Long issue\n\nxxxx")


def test_dry_run_reports_counts_and_writes_nothing(tmp_path, monkeypatch):
    items = [_item("1", "First", "Body"), _item("2", "Second", "Body")]
    root = _project(tmp_path, monkeypatch, [_target()])
    _install_registry(monkeypatch, {"fake": _source_class(items)})

    dry = intent_pull.pull_intents(root, dry_run=True)

    payload = _payload(dry)
    _validate(payload)
    assert payload["dry_run"] is True
    assert payload["fetched"] == 2
    assert payload["recorded"] == 2
    assert payload["intent_ids"] == []
    assert not (root / ".snodo" / "intents").exists()
    assert not (root / ".snodo" / "audit.log").exists()

    intent_pull.pull_intents(root)
    items[0] = _item("1", "First", "Body changed")
    dry_again = intent_pull.pull_intents(root, dry_run=True)
    payload = _payload(dry_again)
    assert payload["recorded"] == 0
    assert payload["superseded"] == 1
    assert payload["unchanged"] == 1
    assert payload["intent_ids"] == []
    assert len(IntentStore(root).list()) == 2


def test_failing_plugin_fails_target_and_other_targets_run(tmp_path, monkeypatch):
    root = _project(
        tmp_path,
        monkeypatch,
        [
            _target("good", "good"),
            _target("bad", "bad", token="intent-secret"),
            _target("missing", "missing"),
        ],
    )
    _install_registry(
        monkeypatch,
        {
            "good": _source_class([_item("1", "Good issue", "Body")]),
            "bad": SecretFailingSource,
        },
    )

    result = intent_pull.pull_intents(root)

    assert result["ok"] is False
    good = _payload(result, "good")
    bad_entry = next(row for row in result["results"] if row["name"] == "bad")
    missing_entry = next(row for row in result["results"] if row["name"] == "missing")
    _validate(good)
    assert good["recorded"] == 1
    assert bad_entry["ok"] is False
    assert missing_entry["ok"] is False
    _validate(bad_entry["result"])
    assert bad_entry["result"]["failed"] == 1
    assert bad_entry["result"]["failures"][0] == bad_entry["error"]
    assert missing_entry["result"]["failed"] == 1
    assert "intent-secret" not in repr(result)
    assert "[REDACTED]" in repr(result)
    assert len(IntentStore(root).list()) == 1


def test_failing_item_is_counted_and_others_continue(tmp_path, monkeypatch):
    items = [
        _item("1", "Good", "Body"),
        _item("2", "Bad", "Body", url=""),
    ]
    root = _project(tmp_path, monkeypatch, [_target()])
    _install_registry(monkeypatch, {"fake": _source_class(items)})

    result = intent_pull.pull_intents(root)

    payload = _payload(result)
    _validate(payload)
    assert result["ok"] is False
    assert payload["ok"] is False
    assert payload["fetched"] == 2
    assert payload["recorded"] == 1
    assert payload["failed"] == 1
    assert len(payload["failures"]) == 1
    assert "IntentError" in payload["failures"][0]
    assert len(payload["intent_ids"]) == 1
    assert len(IntentStore(root).list()) == 1


def test_limit_is_passed_through_and_targets_select(tmp_path, monkeypatch):
    limits_one = []
    limits_two = []
    root = _project(
        tmp_path,
        monkeypatch,
        [_target("fake", "one"), _target("other", "two")],
    )
    _install_registry(
        monkeypatch,
        {
            "fake": _source_class([_item("1")], limits_one),
            "other": _source_class([_item("2")], limits_two),
        },
    )

    selected = intent_pull.pull_intents(root, targets="other:two", limit=7)

    assert [row["name"] for row in selected["results"]] == ["two"]
    assert limits_two == [7]
    assert limits_one == []
    _payload(selected, "two")

    intent_pull.pull_intents(root, targets=["fake:one"])
    assert limits_one == [50]
