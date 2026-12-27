"""Contract tests for the optional plugin catalogue."""

import re
import tomllib
from pathlib import Path

from snodo.tools.plugin_catalogue import (
    PLUGINS,
    get_plugin,
    get_plugin_by_distribution,
    list_plugins,
)

ROOT = Path(__file__).resolve().parents[2]
_GROUP_KIND = {
    "snodo.providers": "provider",
    "snodo.validator_tools": "validator-tool",
    "snodo.trackers": "tracker",
    "snodo.intent_sources": "source",
}


def test_catalogue_names_and_lookup_helpers_are_unique() -> None:
    names = [plugin.name for plugin in PLUGINS]
    distributions = [plugin.distribution for plugin in PLUGINS]

    assert len(names) == len(set(names))
    assert len(distributions) == len(set(distributions))
    assert list_plugins() == PLUGINS
    for plugin in PLUGINS:
        assert get_plugin(plugin.name) == plugin
        assert get_plugin_by_distribution(plugin.distribution) == plugin
    assert get_plugin("missing") is None
    assert get_plugin_by_distribution("snodo-provider-missing") is None


def test_catalogue_distribution_naming_matches_entry_point_group() -> None:
    for plugin in PLUGINS:
        kind = _GROUP_KIND[plugin.entry_point_group]
        assert re.fullmatch(rf"snodo-{re.escape(kind)}-[a-z0-9]+(?:-[a-z0-9]+)*", plugin.distribution)


def test_catalogue_entries_match_workspace_package_metadata() -> None:
    package_metadata = {}
    for project_file in (ROOT / "packages").glob("*/pyproject.toml"):
        data = tomllib.loads(project_file.read_text(encoding="utf-8"))
        project_name = data.get("project", {}).get("name")
        if project_name:
            package_metadata[project_name] = data

    for plugin in PLUGINS:
        assert plugin.distribution in package_metadata
        project = package_metadata[plugin.distribution]["project"]
        assert project["name"] == plugin.distribution
        assert plugin.entry_point_group in project.get("entry-points", {})


def test_jira_tracker_is_available_in_catalogue() -> None:
    plugin = get_plugin("jira")

    assert plugin is not None
    assert plugin.distribution == "snodo-tracker-jira"
    assert plugin.entry_point_group == "snodo.trackers"
    assert plugin.description == "Jira tracker for synchronizing Snodo plans."
    assert plugin.bundled is False


def test_linear_tracker_is_available_in_catalogue() -> None:
    plugin = get_plugin("linear")

    assert plugin is not None
    assert plugin.distribution == "snodo-tracker-linear"
    assert plugin.entry_point_group == "snodo.trackers"
    assert plugin.description == "Linear tracker for synchronizing Snodo plans."
    assert plugin.bundled is False


def test_notion_tracker_is_available_in_catalogue() -> None:
    plugin = get_plugin("notion")

    assert plugin is not None
    assert plugin.distribution == "snodo-tracker-notion"
    assert plugin.entry_point_group == "snodo.trackers"
    assert plugin.description == "Notion tracker for synchronizing Snodo plans."
    assert plugin.bundled is False


def test_github_issues_source_is_available_in_catalogue() -> None:
    plugin = get_plugin("github-issues")

    assert plugin is not None
    assert plugin.distribution == "snodo-source-github"
    assert plugin.entry_point_group == "snodo.intent_sources"
    assert plugin.description == "GitHub issues source for recording Snodo intents."
    assert plugin.bundled is False
