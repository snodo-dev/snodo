"""Discovery and lookup for ``snodo.trackers`` plugins."""

from __future__ import annotations

import logging
from typing import Type

from snodo.trackers.base import Tracker, TrackerError

_logger = logging.getLogger(__name__)


class TrackerRegistry:
    """Discover and cache tracker plugin classes by entry-point name."""

    def __init__(self) -> None:
        self._trackers: dict[str, Type[Tracker]] = {}
        self._plugin_load_failures: dict[str, str] = {}
        self._loaded_plugins: set[str] = set()

    def discover_plugins(self) -> None:
        """Load tracker classes; discovery and plugin failures never escape."""
        self._trackers.clear()
        self._plugin_load_failures.clear()
        self._loaded_plugins.clear()
        try:
            from importlib.metadata import entry_points

            plugins = entry_points(group="snodo.trackers")
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            self._plugin_load_failures["<discovery>"] = message
            _logger.warning("Could not discover snodo.trackers entry points: %s", message)
            return

        for plugin in plugins:
            try:
                tracker_class = plugin.load()
                if not isinstance(tracker_class, type) or not issubclass(tracker_class, Tracker):
                    raise TypeError("entry point must load a Tracker subclass")
                if tracker_class is Tracker:
                    raise TypeError("entry point must load a concrete Tracker subclass")
                self._trackers[plugin.name] = tracker_class
                self._loaded_plugins.add(plugin.name)
            except Exception as exc:
                message = f"{type(exc).__name__}: {exc}"
                self._plugin_load_failures[plugin.name] = message
                _logger.warning("Could not load tracker plugin '%s': %s", plugin.name, message)

    def lookup(self, name: str) -> Type[Tracker]:
        """Return a tracker class or explain how to install its plugin."""
        if name in self._trackers:
            return self._trackers[name]
        if name in self._plugin_load_failures:
            raise TrackerError(
                f"Could not load tracker plugin '{name}': {self._plugin_load_failures[name]}"
            )
        raise TrackerError(
            f"Unknown tracker '{name}'. Install its plugin with 'snodo plugins install {name}'."
        )

    def plugin_operations(self) -> dict[str, frozenset[str]]:
        """Return declared operations for loaded plugins and none for failures."""
        result = {name: frozenset(tracker.operations) for name, tracker in self._trackers.items()}
        result.update({name: frozenset() for name in self._plugin_load_failures})
        return result

    def plugin_load_failures(self) -> dict[str, str]:
        """Return discovery and plugin load failures."""
        return self._plugin_load_failures.copy()

    def plugin_status(self) -> dict[str, dict[str, str]]:
        """Return installed and failed tracker entry points."""
        result = {name: {"status": "installed", "error": ""} for name in self._loaded_plugins}
        result.update(
            {name: {"status": "failed", "error": error}
             for name, error in self._plugin_load_failures.items()}
        )
        return result


_default_registry = TrackerRegistry()
_default_registry.discover_plugins()
