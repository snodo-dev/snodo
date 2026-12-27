from jsonschema import Draft202012Validator
import pytest

from snodo.integrations import (
    IntegrationContractError,
    categories,
    get_category,
    get_operation,
    require_operation,
)


def test_lists_and_looks_up_tracker_sync_contract():
    assert [category.name for category in categories()] == ["trackers", "intent_sources"]
    tracker = get_category("trackers")
    assert tracker.entry_point_group == "snodo.trackers"
    assert [operation.name for operation in tracker.operations] == ["sync"]
    sync = get_operation("trackers", "sync")
    assert sync.name == "sync"
    assert sync.external_effect is True
    assert require_operation("trackers", "sync") is sync


def test_unknown_category_has_clear_error():
    with pytest.raises(IntegrationContractError, match="Unknown integration category 'unknown'"):
        get_category("unknown")


def test_unknown_operation_has_clear_error():
    with pytest.raises(IntegrationContractError, match="Unknown operation 'publish'"):
        get_operation("trackers", "publish")
    with pytest.raises(IntegrationContractError, match="Unknown operation 'publish'"):
        require_operation("trackers", "publish")


def test_tracker_sync_schemas_are_valid_json_schema_objects():
    sync = get_operation("trackers", "sync")
    for schema in (sync.arguments_schema, sync.result_schema):
        assert isinstance(schema, dict)
        Draft202012Validator.check_schema(schema)
    assert sync.arguments_schema["properties"]["plan"]["type"] == "string"
    assert sync.arguments_schema["properties"]["dry_run"]["type"] == "boolean"
    assert sync.result_schema["properties"]["schema"]["const"] == "snodo.tracker_sync.v1"


def test_looks_up_intent_sources_pull_contract():
    intent_sources = get_category("intent_sources")
    assert intent_sources.entry_point_group == "snodo.intent_sources"
    assert [operation.name for operation in intent_sources.operations] == ["pull"]
    pull = get_operation("intent_sources", "pull")
    assert pull.name == "pull"
    assert pull.external_effect is False
    assert require_operation("intent_sources", "pull") is pull


def test_intent_sources_unknown_operation_is_refused():
    with pytest.raises(IntegrationContractError, match="Unknown operation 'sync'"):
        get_operation("intent_sources", "sync")
    with pytest.raises(IntegrationContractError, match="Unknown operation 'sync'"):
        require_operation("intent_sources", "sync")


def test_intent_pull_schemas_are_valid_json_schema_objects():
    pull = get_operation("intent_sources", "pull")
    for schema in (pull.arguments_schema, pull.result_schema):
        assert isinstance(schema, dict)
        Draft202012Validator.check_schema(schema)

    arguments = pull.arguments_schema
    assert arguments["additionalProperties"] is False
    assert arguments["properties"]["dry_run"] == {"type": "boolean", "default": False}
    assert arguments["properties"]["limit"] == {
        "type": "integer", "minimum": 1, "maximum": 100, "default": 50,
    }

    result = pull.result_schema
    assert result["additionalProperties"] is False
    properties = result["properties"]
    assert properties["schema"] == {"const": "snodo.intent_pull.v1"}
    for field in ("ok", "dry_run"):
        assert properties[field]["type"] == "boolean"
    for field in ("fetched", "recorded", "superseded", "unchanged", "failed"):
        assert properties[field]["type"] == "integer"
    for field in ("failures", "intent_ids"):
        assert properties[field] == {"type": "array", "items": {"type": "string"}}
    assert result["required"] == [
        "schema", "ok", "dry_run", "fetched", "recorded", "superseded",
        "unchanged", "failed", "failures", "intent_ids",
    ]
