"""Shared status view of optional entry-point plugins."""

from __future__ import annotations

from collections.abc import Callable

_DISCOVERY_KEYS = {"*", "<discovery>"}


def extension_plugin_status() -> dict[str, dict[str, dict[str, str]]]:
    """Return installed and failed plugin status for all supported groups.

    Registry discovery remains owned by each registry. This module only
    aggregates their reports and normalizes group-level discovery failures.
    """
    from snodo.coders import coder_plugin_status
    from snodo.predicates.registry import _default_registry as predicates
    from snodo.providers.registry import provider_plugin_status
    from snodo.validators.registry import _default_registry as validators
    from snodo.trackers.registry import _default_registry as trackers
    from snodo.validators.tool_registry import _default_registry as validator_tools

    groups: tuple[tuple[str, Callable[[], dict]], ...] = (
        ("snodo.providers", provider_plugin_status),
        ("snodo.validators", validators.plugin_status),
        ("snodo.validator_tools", validator_tools.plugin_status),
        ("snodo.predicates", predicates.plugin_status),
        ("snodo.coders", coder_plugin_status),
        ("snodo.trackers", trackers.plugin_status),
    )
    result = {}
    for group, get_status in groups:
        status = get_status()
        discovery = {key: value for key, value in status.items() if key in _DISCOVERY_KEYS}
        if discovery:
            status = {key: value for key, value in status.items() if key not in _DISCOVERY_KEYS}
            status["<discovery>"] = next(iter(discovery.values()))
        result[group] = status
    return result
