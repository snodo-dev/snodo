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
    assert [category.name for category in categories()] == ["trackers"]
    tracker = get_category("trackers")
    assert tracker.entry_point_group == "snodo.trackers"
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
