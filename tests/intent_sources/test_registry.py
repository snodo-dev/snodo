"""Tests for intent-source plugin discovery and lookup."""

from unittest.mock import MagicMock, patch

import pytest

from snodo.intent_sources import IntentSource, IntentSourceError, IntentSourceRegistry, SourceItem


class ExampleSource(IntentSource):
    def list_items(self, limit: int) -> list[SourceItem]:
        raise NotImplementedError


class AbstractSource(IntentSource):
    pass


class CustomOperationsSource(IntentSource):
    operations = frozenset({"pull", "inspect"})

    def list_items(self, limit: int) -> list[SourceItem]:
        raise NotImplementedError


def entry_point(name, loaded=None, error=None):
    point = MagicMock()
    point.name = name
    if error is not None:
        point.load.side_effect = error
    else:
        point.load.return_value = loaded
    return point


def test_discovers_intent_source_subclass_from_fake_entry_point():
    registry = IntentSourceRegistry()
    point = entry_point("example", ExampleSource)

    with patch("importlib.metadata.entry_points", return_value=[point]):
        registry.discover_plugins()

    assert registry.lookup("example") is ExampleSource
    assert registry.plugin_status() == {"example": {"status": "installed", "error": ""}}
    assert registry.plugin_operations() == {"example": frozenset({"pull"})}
    assert registry.plugin_load_failures() == {}


def test_rejects_object_that_is_not_intent_source_subclass():
    registry = IntentSourceRegistry()
    with patch("importlib.metadata.entry_points", return_value=[entry_point("invalid", object)]):
        registry.discover_plugins()

    assert registry.plugin_load_failures() == {
        "invalid": "TypeError: entry point must load an IntentSource subclass"
    }
    assert registry.plugin_status()["invalid"]["status"] == "failed"


def test_rejects_abstract_intent_source_class():
    registry = IntentSourceRegistry()
    with patch(
        "importlib.metadata.entry_points",
        return_value=[entry_point("abstract", AbstractSource)],
    ):
        registry.discover_plugins()

    assert registry.plugin_load_failures() == {
        "abstract": "TypeError: entry point must load a concrete IntentSource subclass"
    }
    assert registry.plugin_status()["abstract"]["status"] == "failed"


def test_rejects_base_intent_source_class():
    registry = IntentSourceRegistry()
    with patch(
        "importlib.metadata.entry_points",
        return_value=[entry_point("base", IntentSource)],
    ):
        registry.discover_plugins()

    assert registry.plugin_load_failures() == {
        "base": "TypeError: entry point must load a concrete IntentSource subclass"
    }


def test_records_entry_point_import_failure():
    registry = IntentSourceRegistry()
    with patch(
        "importlib.metadata.entry_points",
        return_value=[entry_point("broken", error=ImportError("missing dependency"))],
    ):
        registry.discover_plugins()

    assert registry.plugin_load_failures()["broken"] == "ImportError: missing dependency"
    assert registry.plugin_operations() == {"broken": frozenset()}


def test_records_discovery_failure():
    registry = IntentSourceRegistry()
    with patch("importlib.metadata.entry_points", side_effect=RuntimeError("metadata unavailable")):
        registry.discover_plugins()

    assert registry.plugin_load_failures() == {
        "<discovery>": "RuntimeError: metadata unavailable"
    }
    assert registry.plugin_status()["<discovery>"]["status"] == "failed"


def test_lookup_unknown_name_reports_install_command():
    registry = IntentSourceRegistry()
    with pytest.raises(IntentSourceError, match="snodo plugin install github"):
        registry.lookup("github")


def test_plugin_operations_reports_declared_operations():
    registry = IntentSourceRegistry()
    with patch(
        "importlib.metadata.entry_points",
        return_value=[entry_point("custom", CustomOperationsSource)],
    ):
        registry.discover_plugins()

    assert registry.plugin_operations() == {"custom": frozenset({"pull", "inspect"})}
