from pathlib import Path

import pytest
import yaml

from snodo.compiler.models import IntegrationTarget, Protocol
from snodo.infrastructure import integration_targets

PROJECT_ID = "github.com/example/repo"
OTHER_PROJECT_ID = "github.com/example/other"
SITE = "https://example.atlassian.net"
PROJECT_KEY = "FICTIONAL"


@pytest.fixture(autouse=True)
def _isolated_snodo_home(monkeypatch, tmp_path):
    home = tmp_path / "isolated-snodo-home"
    home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(home))


def _protocol(integrations=()):
    return Protocol(
        protocol_id="test",
        name="Test",
        modes=[{"mode_id": "work", "name": "Work"}],
        validators=[{"validator_id": "check", "validator_type": "test"}],
        initial_mode="work",
        integrations=list(integrations),
    )


def _install_protocol(monkeypatch, integrations=()):
    protocol = _protocol(integrations)
    monkeypatch.setattr(integration_targets, "load_protocol", lambda _path: protocol)
    return protocol


def _set_project_id(monkeypatch, project_id=PROJECT_ID):
    monkeypatch.setattr(
        integration_targets,
        "get_project_id",
        lambda _root: (project_id, "remote"),
    )


def _write_user_entries(monkeypatch, tmp_path, entries, home_name="snodo-home"):
    home = tmp_path / home_name
    home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(home))
    path = home / "integrations.yml"
    path.write_text(yaml.safe_dump({"integrations": entries}), encoding="utf-8")
    return path


def _jira_target(name="product", enabled=True, settings=None):
    return IntegrationTarget(
        category="trackers",
        plugin="jira",
        name=name,
        enabled=enabled,
        settings=settings or {},
    )


def test_no_integration_section_returns_empty_list(monkeypatch, tmp_path):
    monkeypatch.setattr(integration_targets, "load_protocol", lambda _path: _protocol())

    assert integration_targets.load_integration_targets(tmp_path, "trackers") == []


def test_returns_all_category_targets_with_copied_tracker_settings(monkeypatch, tmp_path):
    first_settings = {"url": "https://one.example", "nested": {"value": 1}}
    protocol = _protocol(
        [
            IntegrationTarget(
                category="trackers", plugin="github", name="main", settings=first_settings
            ),
            IntegrationTarget(
                category="trackers", plugin="github", name="archive", enabled=False
            ),
            IntegrationTarget(category="other", plugin="unused"),
        ]
    )
    monkeypatch.setattr(integration_targets, "load_protocol", lambda _path: protocol)

    targets = integration_targets.load_integration_targets(tmp_path, "trackers")

    assert targets == [
        {
            "plugin": "github",
            "name": "main",
            "enabled": True,
            "identity": "github:main",
            "settings": {
                "url": "https://one.example",
                "nested": {"value": 1},
                "tracker": "github",
                "tracker_identity": "github:main",
            },
        },
        {
            "plugin": "github",
            "name": "archive",
            "enabled": False,
            "identity": "github:archive",
            "settings": {"tracker": "github", "tracker_identity": "github:archive"},
        },
    ]
    targets[0]["settings"]["nested"]["value"] = 2
    assert protocol.integrations[0].settings["nested"]["value"] == 1


def test_unloadable_protocol_error_names_file(monkeypatch, tmp_path):
    monkeypatch.setattr(integration_targets, "load_protocol", lambda _path: None)
    protocol_path = Path(tmp_path) / ".snodo" / "protocol.yml"

    with pytest.raises(ValueError, match=str(protocol_path)):
        integration_targets.load_integration_targets(tmp_path, "trackers")


def test_no_user_file_returns_protocol_targets_only(monkeypatch, tmp_path):
    _install_protocol(monkeypatch, [_jira_target(settings={"site": SITE})])
    _set_project_id(monkeypatch)

    targets = integration_targets.load_integration_targets(tmp_path, "trackers")

    assert targets == [
        {
            "plugin": "jira",
            "name": "product",
            "enabled": True,
            "identity": "jira:product",
            "settings": {
                "site": SITE,
                "tracker": "jira",
                "tracker_identity": "jira:product",
            },
        }
    ]


def test_user_entry_for_this_project_is_added_after_protocol_targets(
    monkeypatch, tmp_path
):
    _install_protocol(monkeypatch, [_jira_target(name="shared", settings={"site": SITE})])
    _set_project_id(monkeypatch)
    _write_user_entries(
        monkeypatch,
        tmp_path,
        [
            {
                "project_name": PROJECT_ID,
                "category": "trackers",
                "plugin": "jira",
                "name": "personal",
                "settings": {"site": SITE, "project_key": PROJECT_KEY},
            }
        ],
    )

    targets = integration_targets.load_integration_targets(tmp_path, "trackers")

    assert [target["identity"] for target in targets] == [
        "jira:shared",
        "jira:personal",
    ]
    assert targets[1] == {
        "plugin": "jira",
        "name": "personal",
        "enabled": True,
        "identity": "jira:personal",
        "settings": {
            "site": SITE,
            "project_key": PROJECT_KEY,
            "tracker": "jira",
            "tracker_identity": "jira:personal",
        },
    }


def test_user_entry_replaces_protocol_target_as_a_whole(monkeypatch, tmp_path):
    protocol = _install_protocol(
        monkeypatch,
        [
            _jira_target(
                settings={
                    "site": SITE,
                    "project_key": "OLDKEY",
                    "status_mapping": {"pending": "To Do"},
                }
            )
        ],
    )
    _set_project_id(monkeypatch)
    _write_user_entries(
        monkeypatch,
        tmp_path,
        [
            {
                "project_name": PROJECT_ID,
                "category": "trackers",
                "plugin": "jira",
                "name": "product",
                "settings": {"site": SITE, "project_key": PROJECT_KEY},
            }
        ],
    )

    targets = integration_targets.load_integration_targets(tmp_path, "trackers")

    assert len(targets) == 1
    assert targets[0]["settings"] == {
        "site": SITE,
        "project_key": PROJECT_KEY,
        "tracker": "jira",
        "tracker_identity": "jira:product",
    }
    assert "status_mapping" not in targets[0]["settings"]
    assert protocol.integrations[0].settings["project_key"] == "OLDKEY"


def test_entry_for_another_project_is_ignored_without_inspecting_settings(
    monkeypatch, tmp_path
):
    _install_protocol(monkeypatch, [_jira_target(name="shared", settings={"site": SITE})])
    _set_project_id(monkeypatch)
    _write_user_entries(
        monkeypatch,
        tmp_path,
        [
            {
                "project_name": OTHER_PROJECT_ID,
                "settings": "not-a-mapping",
                "token": "other-project-secret",
            },
            {
                "project_name": PROJECT_ID,
                "category": "trackers",
                "plugin": "jira",
                "name": "personal",
                "settings": {"site": SITE, "project_key": PROJECT_KEY},
            },
        ],
    )

    targets = integration_targets.load_integration_targets(tmp_path, "trackers")

    assert [target["identity"] for target in targets] == [
        "jira:shared",
        "jira:personal",
    ]


def test_enabled_false_switches_shared_target_off(monkeypatch, tmp_path):
    _install_protocol(
        monkeypatch,
        [
            _jira_target(
                settings={"site": SITE, "project_key": PROJECT_KEY}
            )
        ],
    )
    _set_project_id(monkeypatch)
    _write_user_entries(
        monkeypatch,
        tmp_path,
        [
            {
                "project_name": PROJECT_ID,
                "category": "trackers",
                "plugin": "jira",
                "name": "product",
                "enabled": False,
            }
        ],
    )

    targets = integration_targets.load_integration_targets(tmp_path, "trackers")

    assert targets == [
        {
            "plugin": "jira",
            "name": "product",
            "enabled": False,
            "identity": "jira:product",
            "settings": {"tracker": "jira", "tracker_identity": "jira:product"},
        }
    ]


def test_entry_missing_project_name_names_file_and_position(monkeypatch, tmp_path):
    _install_protocol(monkeypatch)
    _set_project_id(monkeypatch)
    path = _write_user_entries(
        monkeypatch,
        tmp_path,
        [
            {
                "project_name": PROJECT_ID,
                "category": "trackers",
                "plugin": "jira",
                "name": "first",
            },
            {
                "category": "trackers",
                "plugin": "jira",
                "name": "second",
                "settings": {"token": "hidden-settings-value"},
            },
        ],
    )

    with pytest.raises(ValueError) as exc_info:
        integration_targets.load_integration_targets(tmp_path, "trackers")

    message = str(exc_info.value)
    assert str(path) in message
    assert "position 2" in message
    assert "project_name" in message
    assert "hidden-settings-value" not in message


def test_duplicate_key_for_this_project_names_file_and_position(monkeypatch, tmp_path):
    _install_protocol(monkeypatch)
    _set_project_id(monkeypatch)
    path = _write_user_entries(
        monkeypatch,
        tmp_path,
        [
            {
                "project_name": PROJECT_ID,
                "category": "trackers",
                "plugin": "jira",
                "name": "product",
                "settings": {"site": SITE, "project_key": PROJECT_KEY},
            },
            {
                "project_name": PROJECT_ID,
                "category": "trackers",
                "plugin": "jira",
                "name": "product",
                "settings": {"token": "hidden-settings-value"},
            },
        ],
    )

    with pytest.raises(ValueError) as exc_info:
        integration_targets.load_integration_targets(tmp_path, "trackers")

    message = str(exc_info.value)
    assert str(path) in message
    assert "position 2" in message
    assert "duplicate" in message.lower()
    assert "hidden-settings-value" not in message


def test_duplicate_key_in_another_project_is_ignored(monkeypatch, tmp_path):
    _install_protocol(monkeypatch)
    _set_project_id(monkeypatch)
    _write_user_entries(
        monkeypatch,
        tmp_path,
        [
            {
                "project_name": OTHER_PROJECT_ID,
                "category": "trackers",
                "plugin": "jira",
                "name": "product",
            },
            {
                "project_name": OTHER_PROJECT_ID,
                "category": "trackers",
                "plugin": "jira",
                "name": "product",
            },
        ],
    )

    assert integration_targets.load_integration_targets(tmp_path, "trackers") == []


def test_malformed_yaml_names_file_and_never_a_value(monkeypatch, tmp_path):
    _install_protocol(monkeypatch)
    _set_project_id(monkeypatch)
    home = tmp_path / "snodo-home"
    home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(home))
    path = home / "integrations.yml"
    path.write_text(
        "integrations:\n"
        f"  - project_name: {PROJECT_ID}\n"
        "    category: trackers\n"
        "    plugin: jira\n"
        "    name: product\n"
        "    settings:\n"
        "      token: hidden-settings-value\n"
        "     broken: [\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError) as exc_info:
        integration_targets.load_integration_targets(tmp_path, "trackers")

    message = str(exc_info.value)
    assert str(path) in message
    assert "Malformed YAML" in message
    assert "hidden-settings-value" not in message


def test_malformed_file_shape_names_file(monkeypatch, tmp_path):
    _install_protocol(monkeypatch)
    _set_project_id(monkeypatch)
    home = tmp_path / "snodo-home"
    home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(home))
    path = home / "integrations.yml"
    path.write_text(
        yaml.safe_dump(
            {
                "integrations": {
                    "project_name": PROJECT_ID,
                    "settings": {"token": "hidden-settings-value"},
                }
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError) as exc_info:
        integration_targets.load_integration_targets(tmp_path, "trackers")

    message = str(exc_info.value)
    assert str(path) in message
    assert "hidden-settings-value" not in message


def test_home_comes_from_snodo_home(monkeypatch, tmp_path):
    _install_protocol(monkeypatch)
    _set_project_id(monkeypatch)
    home = tmp_path / "selected-home"
    home.mkdir()
    (home / "integrations.yml").write_text(
        yaml.safe_dump(
            {
                "integrations": [
                    {
                        "project_name": PROJECT_ID,
                        "category": "trackers",
                        "plugin": "jira",
                        "name": "from-snodo-home",
                        "settings": {"site": SITE, "project_key": PROJECT_KEY},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    default_home = tmp_path / "default-home"
    default_home.mkdir()
    (default_home / "integrations.yml").write_text(
        yaml.safe_dump(
            {
                "integrations": [
                    {
                        "project_name": PROJECT_ID,
                        "category": "trackers",
                        "plugin": "jira",
                        "name": "from-unused-home",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("SNODO_HOME", str(home))

    targets = integration_targets.load_integration_targets(tmp_path, "trackers")

    assert [target["name"] for target in targets] == ["from-snodo-home"]
