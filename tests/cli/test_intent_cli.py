"""CLI coverage for local intent records."""
import json

import yaml
from typer.testing import CliRunner

from snodo.cli.commands.intent_cmd import app
from snodo.infrastructure.intent_store import IntentStore
from snodo.intent_sources import IntentSource, IntentSourceError, SourceItem

runner = CliRunner()


def test_record_show_list_and_json(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".snodo").mkdir()
    recorded = runner.invoke(app, ["record", "Ship safely", "--issue", "#12", "--json"])
    assert recorded.exit_code == 0, recorded.output
    item = json.loads(recorded.output)["intent"]
    assert item["text"] == "Ship safely"
    shown = runner.invoke(app, ["show", item["id"], "--json"])
    assert json.loads(shown.output)["intent"] == {**item, "plans": []}
    listed = runner.invoke(app, ["list", "--json"])
    assert json.loads(listed.output)["intents"] == [item]
    assert runner.invoke(app, ["list"]).exit_code == 0


def test_store_errors_are_reported(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".snodo").mkdir()
    result = runner.invoke(app, ["show", "int_abcdef"])
    assert result.exit_code != 0
    assert "Intent not found" in result.output
    bad = runner.invoke(app, ["record", "   ", "--json"])
    assert bad.exit_code != 0
    assert json.loads(bad.output)["ok"] is False


def test_supersedes_requires_existing_intent(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".snodo").mkdir()
    older = runner.invoke(app, ["record", "Old intent", "--json"])
    assert older.exit_code == 0, older.output
    older_item = json.loads(older.output)["intent"]
    newer = runner.invoke(app, ["record", "Updated intent", "--supersedes", older_item["id"], "--json"])
    assert newer.exit_code == 0, newer.output
    newer_item = json.loads(newer.output)["intent"]
    assert newer_item["supersedes"] == older_item["id"]

    unknown = runner.invoke(app, ["record", "Invalid reference", "--supersedes", "int_abcdef"])
    assert unknown.exit_code != 0
    assert "Intent" in unknown.output


def test_show_lists_plans_that_name_the_intent(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".snodo").mkdir()
    recorded = runner.invoke(app, ["record", "Trace me", "--json"])
    item = json.loads(recorded.output)["intent"]
    plan_dir = tmp_path / ".snodo" / "plans" / "traced"
    plan_dir.mkdir(parents=True)
    (plan_dir / "plan.yml").write_text(yaml.safe_dump({
        "name": "traced", "intent": "example", "intent_ref": item["id"],
        "waves": [{"id": "w1", "tasks": ["task"]}],
    }))
    (plan_dir / "status.json").write_text(json.dumps({"tasks": {"task": {"status": "completed"}}}))

    shown = runner.invoke(app, ["show", item["id"], "--json"])
    assert shown.exit_code == 0, shown.output
    assert json.loads(shown.output)["intent"]["plans"] == [
        {"name": "traced", "status_counts": {"completed": 1}},
    ]
    text = runner.invoke(app, ["show", item["id"]])
    assert "Plan: traced (completed: 1)" in text.output

    other = json.loads(runner.invoke(app, ["record", "No plans", "--json"]).output)["intent"]
    assert json.loads(runner.invoke(app, ["show", other["id"], "--json"]).output)["intent"]["plans"] == []


def _source_class(items, limits=None, error=None):
    class FakeSource(IntentSource):
        def list_items(self, limit: int) -> list[SourceItem]:
            if limits is not None:
                limits.append(limit)
            if error is not None:
                raise error
            return list(items)

    return FakeSource


def _install_sources(monkeypatch, sources):
    class FakeRegistry:
        def discover_plugins(self):
            pass

        def lookup(self, name):
            if name in sources:
                return sources[name]
            raise IntentSourceError(f"Unknown intent source '{name}'.")

    monkeypatch.setattr("snodo.intent_sources.registry.IntentSourceRegistry", FakeRegistry)


def _pull_project(tmp_path, monkeypatch, targets):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    (tmp_path / ".snodo").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".snodo" / "protocol.yml").write_text(yaml.safe_dump({
        "protocol_id": "intent_pull_test",
        "name": "Intent Pull Test",
        "initial_mode": "producer",
        "modes": [{
            "mode_id": "producer", "name": "Producer", "tools": ["plan"],
            "validators": ["quality"],
        }],
        "validators": [{
            "validator_id": "quality", "validator_type": "quality",
            "tooling": {"test_command": "true"}, "criteria": ["works"],
        }],
        "integrations": targets,
    }))


def _pull_target(plugin="fake", name="one", **settings):
    return {
        "category": "intent_sources", "plugin": plugin, "name": name,
        "settings": settings,
    }


def _source_item(external_id="1", title="Title", body="Body"):
    return SourceItem(
        external_id=external_id, title=title, body=body,
        url=f"https://example.test/items/{external_id}",
        updated_at="2026-12-27T10:00:00+00:00",
        author="alice", author_role="author",
    )


def test_pull_records_items_and_reports_counts(tmp_path, monkeypatch):
    items = [_source_item("1", "First issue", "Body one"), _source_item("2", "Second", "")]
    _pull_project(tmp_path, monkeypatch, [_pull_target()])
    _install_sources(monkeypatch, {"fake": _source_class(items)})

    result = runner.invoke(app, ["pull"])
    assert result.exit_code == 0, result.output
    assert "fake:one: 2 recorded, 0 superseded, 0 unchanged, 0 failed" in result.output
    assert "First issue" in result.output
    records = IntentStore(tmp_path).list()
    assert len(records) == 2
    first = next(record for record in records if record["source"]["external_id"] == "1")
    assert first["id"] in result.output
    assert "First issue" in first["text"]


def test_pull_repeat_reports_unchanged(tmp_path, monkeypatch):
    items = [_source_item("1", "First issue", "Body one")]
    _pull_project(tmp_path, monkeypatch, [_pull_target()])
    _install_sources(monkeypatch, {"fake": _source_class(items)})

    first = runner.invoke(app, ["pull"])
    assert first.exit_code == 0, first.output
    second = runner.invoke(app, ["pull"])
    assert second.exit_code == 0, second.output
    assert "fake:one: 0 recorded, 0 superseded, 1 unchanged, 0 failed" in second.output
    assert len(IntentStore(tmp_path).list()) == 1


def test_pull_dry_run_reports_counts_and_writes_nothing(tmp_path, monkeypatch):
    items = [_source_item("1", "First issue", "Body one"), _source_item("2", "Second", "")]
    _pull_project(tmp_path, monkeypatch, [_pull_target()])
    _install_sources(monkeypatch, {"fake": _source_class(items)})

    result = runner.invoke(app, ["pull", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "fake:one: 2 recorded, 0 superseded, 0 unchanged, 0 failed" in result.output
    assert "nothing was written" in result.output
    assert not (tmp_path / ".snodo" / "intents").exists()
    assert not (tmp_path / ".snodo" / "audit.log").exists()


def test_pull_source_narrows_targets(tmp_path, monkeypatch):
    _pull_project(tmp_path, monkeypatch, [
        _pull_target("fake", "one"),
        _pull_target("other", "two"),
    ])
    _install_sources(monkeypatch, {
        "fake": _source_class([_source_item("1", "Fake issue", "Body")]),
        "other": _source_class([_source_item("2", "Other issue", "Body")]),
    })

    result = runner.invoke(app, ["pull", "--source", "fake:one"])
    assert result.exit_code == 0, result.output
    assert "fake:one" in result.output
    assert "other:two" not in result.output
    records = IntentStore(tmp_path).list()
    assert len(records) == 1
    assert records[0]["source"]["service"] == "fake"

    plugin = runner.invoke(app, ["pull", "--source", "other"])
    assert plugin.exit_code == 0, plugin.output
    assert "other:two" in plugin.output and "fake:one" not in plugin.output

    both = runner.invoke(app, ["pull", "--source", "fake:one", "--source", "other:two"])
    assert both.exit_code == 0, both.output
    assert "fake:one" in both.output and "other:two" in both.output


def test_pull_failing_target_exits_nonzero(tmp_path, monkeypatch):
    _pull_project(tmp_path, monkeypatch, [
        _pull_target("good", "good"),
        _pull_target("bad", "bad"),
    ])
    _install_sources(monkeypatch, {
        "good": _source_class([_source_item("1", "Good issue", "Body")]),
        "bad": _source_class([], error=IntentSourceError("service unavailable")),
    })

    result = runner.invoke(app, ["pull"])
    assert result.exit_code != 0
    assert "good:good: 1 recorded, 0 superseded, 0 unchanged, 0 failed" in result.output
    assert "bad:bad: 0 recorded, 0 superseded, 0 unchanged, 1 failed" in result.output
    assert "service unavailable" in result.output
    assert len(IntentStore(tmp_path).list()) == 1


def test_pull_no_targets_explains_setup(tmp_path, monkeypatch):
    _pull_project(tmp_path, monkeypatch, [])
    result = runner.invoke(app, ["pull"])
    assert result.exit_code != 0
    assert "intent_sources target" in result.output
    assert "integrations.yml" in result.output
    assert "snodo plugin install" in result.output


def test_pull_json_shape(tmp_path, monkeypatch):
    items = [_source_item("1", "First issue", "Body one")]
    _pull_project(tmp_path, monkeypatch, [_pull_target()])
    _install_sources(monkeypatch, {"fake": _source_class(items)})

    result = runner.invoke(app, ["pull", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["schema"] == "snodo.intent.pull.v1"
    assert set(payload) == {"schema", "ok", "dry_run", "results"}
    assert payload["ok"] is True and payload["dry_run"] is False
    assert len(payload["results"]) == 1
    entry = payload["results"][0]
    assert entry["plugin"] == "fake" and entry["name"] == "one"
    assert entry["result"]["recorded"] == 1
    assert entry["result"]["fetched"] == 1
    assert len(entry["result"]["intent_ids"]) == 1


def test_pull_json_failure_exits_nonzero(tmp_path, monkeypatch):
    _pull_project(tmp_path, monkeypatch, [_pull_target("bad", "bad")])
    _install_sources(monkeypatch, {
        "bad": _source_class([], error=IntentSourceError("service unavailable")),
    })
    result = runner.invoke(app, ["pull", "--json"])
    assert result.exit_code != 0
    payload = json.loads(result.stdout)
    assert payload["schema"] == "snodo.intent.pull.v1"
    assert payload["ok"] is False
    assert payload["results"][0]["result"]["failed"] == 1
