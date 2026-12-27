"""Catalogue of Snodo's separately packaged entry-point plugins."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Plugin:
    """Metadata for an installable Snodo plugin distribution."""

    name: str
    distribution: str
    entry_point_group: str
    description: str
    bundled: bool


PLUGINS: tuple[Plugin, ...] = (
    Plugin(
        name="github",
        distribution="snodo-provider-github",
        entry_point_group="snodo.providers",
        description="GitHub code-host provider for change requests.",
        bundled=True,
    ),
    Plugin(
        name="gitlab",
        distribution="snodo-provider-gitlab",
        entry_point_group="snodo.providers",
        description="GitLab code-host provider for change requests.",
        bundled=False,
    ),
    Plugin(
        name="github-issues",
        distribution="snodo-source-github",
        entry_point_group="snodo.intent_sources",
        description="GitHub issues source for recording Snodo intents.",
        bundled=False,
    ),
    Plugin(
        name="jira",
        distribution="snodo-tracker-jira",
        entry_point_group="snodo.trackers",
        description="Jira tracker for synchronizing Snodo plans.",
        bundled=False,
    ),
    Plugin(
        name="linear",
        distribution="snodo-tracker-linear",
        entry_point_group="snodo.trackers",
        description="Linear tracker for synchronizing Snodo plans.",
        bundled=False,
    ),
    Plugin(
        name="notion",
        distribution="snodo-tracker-notion",
        entry_point_group="snodo.trackers",
        description="Notion tracker for synchronizing Snodo plans.",
        bundled=False,
    ),
    Plugin(
        name="jev",
        distribution="snodo-validator-tool-jev",
        entry_point_group="snodo.validator_tools",
        description="TypeSafe Jev decision tool for validators.",
        bundled=False,
    ),
)

_BY_NAME = {plugin.name: plugin for plugin in PLUGINS}
_BY_DISTRIBUTION = {plugin.distribution: plugin for plugin in PLUGINS}


def list_plugins() -> tuple[Plugin, ...]:
    """Return all catalogue entries in their stable display order."""
    return PLUGINS


def get_plugin(name: str) -> Plugin | None:
    """Look up a plugin by its short name."""
    return _BY_NAME.get(name)


def get_plugin_by_distribution(distribution: str) -> Plugin | None:
    """Look up a plugin by its Python distribution name."""
    return _BY_DISTRIBUTION.get(distribution)
