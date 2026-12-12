"""Tests for tracker plugin discovery and lookup."""

from unittest.mock import MagicMock, patch

import pytest

from snodo.trackers import Tracker, TrackerError, TrackerRegistry


class ExampleTracker(Tracker):
    def ensure_item(self, reference, title, parent, status):
        raise NotImplementedError

    def set_status(self, item, status):
        raise NotImplementedError

    def find_item(self, reference):
        raise NotImplementedError


def entry_point(name, loaded=None, error=None):
    point = MagicMock()
    point.name = name
    if error is not None:
        point.load.side_effect = error
    else:
        point.load.return_value = loaded
    return point


def test_discovers_tracker_subclass_from_fake_entry_point():
    registry = TrackerRegistry()
    point = entry_point("example", ExampleTracker)

    with patch("importlib.metadata.entry_points", return_value=[point]):
        registry.discover_plugins()

    assert registry.lookup("example") is ExampleTracker
    assert registry.plugin_status() == {"example": {"status": "installed", "error": ""}}
    assert registry.plugin_operations() == {"example": frozenset({"sync"})}
    assert registry.plugin_load_failures() == {}


def test_rejects_object_that_is_not_tracker_subclass():
    registry = TrackerRegistry()
    with patch("importlib.metadata.entry_points", return_value=[entry_point("invalid", object)]):
        registry.discover_plugins()

    assert registry.plugin_load_failures() == {
        "invalid": "TypeError: entry point must load a Tracker subclass"
    }
    assert registry.plugin_status()["invalid"]["status"] == "failed"


def test_records_entry_point_import_failure():
    registry = TrackerRegistry()
    with patch(
        "importlib.metadata.entry_points",
        return_value=[entry_point("broken", error=ImportError("missing dependency"))],
    ):
        registry.discover_plugins()

    assert registry.plugin_load_failures()["broken"] == "ImportError: missing dependency"
    assert registry.plugin_operations() == {"broken": frozenset()}


def test_records_discovery_failure():
    registry = TrackerRegistry()
    with patch("importlib.metadata.entry_points", side_effect=RuntimeError("metadata unavailable")):
        registry.discover_plugins()

    assert registry.plugin_load_failures() == {
        "<discovery>": "RuntimeError: metadata unavailable"
    }
    assert registry.plugin_status()["<discovery>"]["status"] == "failed"


def test_lookup_error_includes_plugin_install_command():
    registry = TrackerRegistry()
    with pytest.raises(TrackerError, match="snodo plugins install github"):
        registry.lookup("github")
