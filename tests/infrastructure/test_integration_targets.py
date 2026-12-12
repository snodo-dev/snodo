from pathlib import Path

import pytest

from snodo.compiler.models import IntegrationTarget, Protocol
from snodo.infrastructure import integration_targets


def _protocol(integrations=()):
    return Protocol(
        protocol_id="test",
        name="Test",
        modes=[{"mode_id": "work", "name": "Work"}],
        validators=[{"validator_id": "check", "validator_type": "test"}],
        initial_mode="work",
        integrations=list(integrations),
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
