"""Link `integrations_file` in config.yml to the integration targets loader."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

from snodo.compiler.models import IntegrationTarget, Protocol
from snodo.config import ConfigManager
from snodo.infrastructure import integration_targets

PROJECT_ID = "github.com/example/repo"
SITE = "https://example.atlassian.net"
PROJECT_KEY = "FICTIONAL"


def _protocol():
    return Protocol(
        protocol_id="test",
        name="Test",
        modes=[{"mode_id": "work", "name": "Work"}],
        validators=[{"validator_id": "check", "validator_type": "test"}],
        initial_mode="work",
        integrations=[
            IntegrationTarget(
                category="trackers",
                plugin="jira",
                name="shared",
                settings={"site": SITE},
            )
        ],
    )


def _install_protocol(monkeypatch):
    protocol = _protocol()
    monkeypatch.setattr(integration_targets, "load_protocol", lambda _path: protocol)


def _set_project_id(monkeypatch):
    monkeypatch.setattr(
        integration_targets,
        "get_project_id",
        lambda _root: (PROJECT_ID, "remote"),
    )


def _make_home(monkeypatch, tmp_path, name="snodo-home"):
    home = tmp_path / name
    home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(home))
    return home


def _write_integrations(path: Path, name: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(
            {
                "integrations": [
                    {
                        "project_name": PROJECT_ID,
                        "category": "trackers",
                        "plugin": "jira",
                        "name": name,
                        "settings": {"site": SITE, "project_key": PROJECT_KEY},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )


def _write_config(home: Path, data: dict):
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yml").write_text(yaml.safe_dump(data), encoding="utf-8")


def _target_names(monkeypatch, tmp_path):
    targets = integration_targets.load_integration_targets(tmp_path, "trackers")
    return [target["name"] for target in targets]


def test_default_path_is_integrations_yml_in_snodo_home(monkeypatch, tmp_path):
    _install_protocol(monkeypatch)
    _set_project_id(monkeypatch)
    home = _make_home(monkeypatch, tmp_path)
    _write_integrations(home / "integrations.yml", "default-target")

    assert _target_names(monkeypatch, tmp_path) == ["shared", "default-target"]


def test_configured_absolute_path_is_used(monkeypatch, tmp_path):
    _install_protocol(monkeypatch)
    _set_project_id(monkeypatch)
    home = _make_home(monkeypatch, tmp_path)
    _write_integrations(home / "integrations.yml", "default-target")
    configured = tmp_path / "elsewhere" / "team-integrations.yml"
    _write_integrations(configured, "absolute-target")
    _write_config(home, {"integrations_file": str(configured)})

    assert _target_names(monkeypatch, tmp_path) == ["shared", "absolute-target"]


def test_configured_relative_path_resolves_against_snodo_home(
    monkeypatch, tmp_path
):
    _install_protocol(monkeypatch)
    _set_project_id(monkeypatch)
    home = _make_home(monkeypatch, tmp_path)
    _write_integrations(home / "config" / "team.yml", "relative-target")
    _write_config(home, {"integrations_file": "config/team.yml"})

    assert _target_names(monkeypatch, tmp_path) == ["shared", "relative-target"]


def test_configured_tilde_path_expands_user_home(monkeypatch, tmp_path):
    _install_protocol(monkeypatch)
    _set_project_id(monkeypatch)
    user_home = tmp_path / "user-home"
    monkeypatch.setenv("HOME", str(user_home))
    home = _make_home(monkeypatch, tmp_path)
    _write_integrations(user_home / "snodo-config" / "integrations.yml", "tilde-target")
    _write_config(home, {"integrations_file": "~/snodo-config/integrations.yml"})

    assert _target_names(monkeypatch, tmp_path) == ["shared", "tilde-target"]


def test_configured_missing_path_is_an_error_naming_the_path(
    monkeypatch, tmp_path
):
    _install_protocol(monkeypatch)
    _set_project_id(monkeypatch)
    home = _make_home(monkeypatch, tmp_path)
    _write_integrations(home / "integrations.yml", "default-target")
    missing = tmp_path / "missing-integrations.yml"
    _write_config(home, {"integrations_file": str(missing)})

    with pytest.raises(ValueError) as exc_info:
        integration_targets.load_integration_targets(tmp_path, "trackers")

    assert str(missing) in str(exc_info.value)
    assert "default-target" not in str(exc_info.value)


def test_unset_key_keeps_default_behaviour(monkeypatch, tmp_path):
    _install_protocol(monkeypatch)
    _set_project_id(monkeypatch)
    home = _make_home(monkeypatch, tmp_path)
    _write_config(home, {"model": "gpt-4o"})
    _write_integrations(home / "integrations.yml", "default-target")

    assert _target_names(monkeypatch, tmp_path) == ["shared", "default-target"]


def test_unset_key_with_absent_default_file_is_not_an_error(monkeypatch, tmp_path):
    _install_protocol(monkeypatch)
    _set_project_id(monkeypatch)
    home = _make_home(monkeypatch, tmp_path)
    _write_config(home, {"model": "gpt-4o"})

    assert _target_names(monkeypatch, tmp_path) == ["shared"]


@pytest.fixture(params=["root", "core"])
def validator(request):
    if request.param == "root":
        from snodo import config_validation
        return config_validation

    path = (
        Path(__file__).resolve().parents[1]
        / "packages/snodo-core/src/snodo/config_validation.py"
    )
    spec = importlib.util.spec_from_file_location(
        "core_config_validation_integrations_file_test", path
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_validation_accepts_string_integrations_file(tmp_path, validator):
    manager = ConfigManager(config_dir=tmp_path)
    manager.save({"integrations_file": "config/team.yml"})

    assert validator.validate_config(manager) == []


def test_validation_reports_non_string_integrations_file(tmp_path, validator):
    manager = ConfigManager(config_dir=tmp_path)
    manager.save({"integrations_file": 123})

    findings = validator.validate_config(manager)

    assert {finding["path"] for finding in findings} == {"integrations_file"}
    assert findings[0]["message"] == "integrations_file must be a path string."
