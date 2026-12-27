"""Discovery and lookup for ``snodo.intent_sources`` plugins."""

from __future__ import annotations

import inspect
import logging
from typing import Type

from snodo.intent_sources.base import IntentSource, IntentSourceError

_logger = logging.getLogger(__name__)


class IntentSourceRegistry:
    """Discover and cache intent-source plugin classes by entry-point name."""

    def __init__(self) -> None:
        self._sources: dict[str, Type[IntentSource]] = {}
        self._plugin_load_failures: dict[str, str] = {}
        self._loaded_plugins: set[str] = set()

    def discover_plugins(self) -> None:
        """Load source classes; discovery and plugin failures never escape."""
        self._sources.clear()
        self._plugin_load_failures.clear()
        self._loaded_plugins.clear()
        try:
            from importlib.metadata import entry_points

            plugins = entry_points(group="snodo.intent_sources")
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            self._plugin_load_failures["<discovery>"] = message
            _logger.warning(
                "Could not discover snodo.intent_sources entry points: %s", message
            )
            return

        for plugin in plugins:
            try:
                source_class = plugin.load()
                if not isinstance(source_class, type) or not issubclass(
                    source_class, IntentSource
                ):
                    raise TypeError("entry point must load an IntentSource subclass")
                if inspect.isabstract(source_class):
                    raise TypeError(
                        "entry point must load a concrete IntentSource subclass"
                    )
                self._sources[plugin.name] = source_class
                self._loaded_plugins.add(plugin.name)
            except Exception as exc:
                message = f"{type(exc).__name__}: {exc}"
                self._plugin_load_failures[plugin.name] = message
                _logger.warning(
                    "Could not load intent source plugin '%s': %s", plugin.name, message
                )

    def lookup(self, name: str) -> Type[IntentSource]:
        """Return a source class or explain how to install its plugin."""
        if name in self._sources:
            return self._sources[name]
        if name in self._plugin_load_failures:
            raise IntentSourceError(
                f"Could not load intent source plugin '{name}': {self._plugin_load_failures[name]}"
            )
        raise IntentSourceError(
            f"Unknown intent source '{name}'. Install its plugin with 'snodo plugin install {name}'."
        )

    def plugin_operations(self) -> dict[str, frozenset[str]]:
        """Return declared operations for loaded plugins and none for failures."""
        result = {name: frozenset(source.operations) for name, source in self._sources.items()}
        result.update({name: frozenset() for name in self._plugin_load_failures})
        return result

    def plugin_load_failures(self) -> dict[str, str]:
        """Return discovery and plugin load failures."""
        return self._plugin_load_failures.copy()

    def plugin_status(self) -> dict[str, dict[str, str]]:
        """Return installed and failed intent-source entry points."""
        result = {name: {"status": "installed", "error": ""} for name in self._loaded_plugins}
        result.update(
            {name: {"status": "failed", "error": error}
             for name, error in self._plugin_load_failures.items()}
        )
        return result


_default_registry = IntentSourceRegistry()
_default_registry.discover_plugins()
