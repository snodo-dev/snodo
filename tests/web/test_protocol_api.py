"""Tests for the read-only dashboard protocol API."""

import hashlib
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError
from starlette.testclient import TestClient

from snodo.compiler.models import ExecutionConfig, QueueConfig
from snodo.mcp.schema import build_protocol_schema_publication
from snodo.protocol_scalar_edit import (
    SCALAR_FIELDS,
    ScalarEditError,
    _INT_FIELDS,
    apply_scalar_edits,
)
from snodo.web.app import create_app
from snodo.web.projects import Project


def _client_for_protocol(tmp_path, source=None):
    project = Project("demo", tmp_path)
    protocol_path = tmp_path / ".snodo" / "protocol.yml"
    protocol_path.parent.mkdir(parents=True, exist_ok=True)
    if source is not None:
        protocol_path.write_text(source, encoding="utf-8")
    return TestClient(create_app([project]), headers={"host": "localhost"}), protocol_path


def _valid_protocol():
    source = (Path(__file__).resolve().parents[2] / ".snodo" / "protocol.yml").read_text(encoding="utf-8")
    protocol = yaml.safe_load(source)
    producer = protocol["modes"][0]
    producer["concurrency"] = 1
    producer["validators"] = ["security", "architecture"]
    second = dict(producer)
    second.update(mode_id="reviewer", name="Reviewer", tools=["read"], validators=["architecture"])
    protocol["modes"] = [producer, second]
    unused = dict(protocol["validators"][0])
    unused.update(validator_id="unused", criteria=["Not assigned to a mode"])
    protocol["validators"].append(unused)
    protocol["initial_mode"] = "producer"
    return yaml.safe_dump(protocol, sort_keys=False)


def test_protocol_api_returns_dashboard_shape_and_rules(tmp_path):
    content = _valid_protocol()
    client, path = _client_for_protocol(tmp_path, content)
    response = client.get("/api/protocol", params={"project": "demo"})
    assert response.status_code == 200
    data = response.json()
    assert data["project"] == "demo"
    assert data["path"] == str(path)
    assert data["etag"] == hashlib.sha256(content.encode()).hexdigest()
    assert data["protocol"] == {
        "id": "snodo-public", "name": "snodo-public (solo, dogfood)",
        "version": "1.0.0", "initial_mode": "producer", "effective_delivery": "local_merge", "disagreement_policy": "majority",
    }
    assert [mode["id"] for mode in data["modes"]] == ["producer", "reviewer"]
    assert data["modes"][0] == {
        "id": "producer", "name": "Producer Mode", "tools": data["modes"][0]["tools"],
        "concurrency": 1, "validators": ["security", "architecture"],
    }
    assert data["modes"][1]["validators"] == ["architecture"]
    assert [validator["id"] for validator in data["validators"]][-1] == "unused"
    unused = data["validators"][-1]
    assert unused["modes"] == []
    assert set(unused) == {"id", "type", "phase", "scope", "severity_cap", "tools", "check_tool_access", "criteria", "modes"}
    assert data["validators"][0]["phase"] == "pre_execute"
    assert data["execution"] == {
        "max_retries": 3, "branch_ttl_days": 7, "max_recovery_depth": 3,
        "max_total_fix_attempts": 10, "branch_prefix": "task", "base_branch": None,
        "delivery": "local_merge", "auto_merge": None, "parallel_runs": 1, "non_blocking": False,
    }
    rules = data["rules"]
    published = build_protocol_schema_publication()["x-snodo-cross-field-rules"]
    assert len(rules) == len(published)
    assert [rule["id"] for rule in rules] == [rule["id"] for rule in published]
    assert all(rule["ok"] is True and rule["description"] == original["description"] for rule, original in zip(rules, published))
    assert client.head("/api/protocol", params={"project": "demo"}).status_code == 200
    assert client.post("/api/protocol", params={"project": "demo"}).status_code == 405


def test_protocol_api_etag_tracks_content(tmp_path):
    client, path = _client_for_protocol(tmp_path, _valid_protocol())
    params = {"project": "demo"}
    first = client.get("/api/protocol", params=params).json()["etag"]
    assert client.get("/api/protocol", params=params).json()["etag"] == first
    path.write_text(path.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
    assert client.get("/api/protocol", params=params).json()["etag"] != first


def test_protocol_api_errors_and_methods(tmp_path):
    client, path = _client_for_protocol(tmp_path)
    params = {"project": "demo"}
    assert client.get("/api/protocol", params=params).json() == {"error": "Protocol file not found or could not be read."}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("protocol_id: [", encoding="utf-8")
    assert client.get("/api/protocol", params=params).json() == {"error": "Protocol file is invalid."}
    path.write_text("not: a valid protocol\n", encoding="utf-8")
    assert client.get("/api/protocol", params=params).json() == {"error": "Protocol file is invalid."}
    assert client.get("/api/protocol", params={"project": "unknown"}).status_code == 404


def test_protocol_api_resolves_mode_delivery_and_legacy_auto_merge(tmp_path):
    protocol = yaml.safe_load(_valid_protocol())
    protocol["execution"].pop("delivery", None)
    protocol["modes"][0]["delivery"] = "push_branch"
    client, path = _client_for_protocol(tmp_path, yaml.safe_dump(protocol, sort_keys=False))
    data = client.get("/api/protocol", params={"project": "demo"}).json()
    assert data["protocol"]["effective_delivery"] == "push_branch"
    assert data["execution"]["delivery"] is None

    protocol["modes"][0].pop("delivery")
    protocol["execution"]["auto_merge"] = False
    path.write_text(yaml.safe_dump(protocol, sort_keys=False), encoding="utf-8")
    data = client.get("/api/protocol", params={"project": "demo"}).json()
    assert data["protocol"]["effective_delivery"] == "leave_unmerged"
    assert data["execution"]["auto_merge"] is False


def test_protocol_api_returns_configured_base_branch(tmp_path):
    protocol = yaml.safe_load(_valid_protocol())
    protocol["execution"]["base_branch"] = "release"
    client, _ = _client_for_protocol(tmp_path, yaml.safe_dump(protocol, sort_keys=False))
    data = client.get("/api/protocol", params={"project": "demo"}).json()
    assert data["execution"]["base_branch"] == "release"
    assert data["execution"] == {
        "max_retries": 3, "branch_ttl_days": 7, "max_recovery_depth": 3,
        "max_total_fix_attempts": 10, "branch_prefix": "task", "base_branch": "release",
        "delivery": "local_merge", "auto_merge": None, "parallel_runs": 1, "non_blocking": False,
    }

SCALAR_MODELS = {"execution": ExecutionConfig, "queue": QueueConfig}
SCALAR_TEXT = """protocol_id: "demo"
execution:
  max_retries: 3
  branch_ttl_days: 7
  max_recovery_depth: 3
  max_total_fix_attempts: 10
  branch_prefix: "task"
queue:
  parallel_runs: 1
  non_blocking: false
"""


def test_scalar_allow_list_matches_config_models():
    assert set(SCALAR_FIELDS) == set(SCALAR_MODELS)
    assert SCALAR_FIELDS["queue"] == frozenset(QueueConfig.model_fields)
    assert SCALAR_FIELDS["execution"] == frozenset(ExecutionConfig.model_fields) - {
        "delivery", "delivery_remote", "auto_merge", "prepare_command",
    }
    expected_ints = {
        field
        for section, fields in SCALAR_FIELDS.items()
        for field in fields
        if SCALAR_MODELS[section].model_fields[field].annotation is int
    }
    assert _INT_FIELDS == expected_ints


def test_scalar_integer_bounds_match_config_models():
    for section, fields in SCALAR_FIELDS.items():
        model = SCALAR_MODELS[section]
        for field in fields:
            model_field = model.model_fields[field]
            if model_field.annotation is not int:
                continue
            lower = next((item.ge for item in model_field.metadata if hasattr(item, "ge")), None)
            upper = next((item.le for item in model_field.metadata if hasattr(item, "le")), None)
            if lower is not None:
                output, _ = apply_scalar_edits(
                    SCALAR_TEXT,
                    [{"section": section, "field": field, "value": lower}],
                )
                assert yaml.safe_load(output)[section][field] == lower
                with pytest.raises(ScalarEditError):
                    apply_scalar_edits(
                        SCALAR_TEXT,
                        [{"section": section, "field": field, "value": lower - 1}],
                    )
            if upper is not None:
                output, _ = apply_scalar_edits(
                    SCALAR_TEXT,
                    [{"section": section, "field": field, "value": upper}],
                )
                assert yaml.safe_load(output)[section][field] == upper
                with pytest.raises(ScalarEditError):
                    apply_scalar_edits(
                        SCALAR_TEXT,
                        [{"section": section, "field": field, "value": upper + 1}],
                    )


@pytest.mark.parametrize("value", [
    "current", "main", "feature/x", "abc123", "a" * 40,
    "", " ", "main branch", "-bad", "tab\tx", "line\nbreak", 5,
])
def test_scalar_base_branch_rule_matches_execution_config(value):
    try:
        ExecutionConfig(base_branch=value)
    except ValidationError:
        model_accepts = False
    else:
        model_accepts = True
    try:
        apply_scalar_edits(
            SCALAR_TEXT,
            [{"section": "execution", "field": "base_branch", "value": value}],
        )
    except ScalarEditError:
        helper_accepts = False
    else:
        helper_accepts = True
    assert helper_accepts == model_accepts


def test_two_projects_with_same_folder_name_open_by_path_and_save_by_path(tmp_path):
    projects = []
    paths = []
    for folder, base_branch in (("first", "first-base"), ("second", "second-base")):
        path = tmp_path / folder / "demo"
        protocol_path = path / ".snodo" / "protocol.yml"
        protocol_path.parent.mkdir(parents=True)
        protocol = yaml.safe_load(_valid_protocol())
        protocol["execution"]["base_branch"] = base_branch
        protocol_path.write_text(yaml.safe_dump(protocol, sort_keys=False), encoding="utf-8")
        projects.append(Project("demo", path))
        paths.append(protocol_path)
    client = TestClient(create_app(projects), headers={"host": "localhost"})

    payloads = []
    for project, base_branch in zip(projects, ("first-base", "second-base")):
        response = client.get("/api/protocol", params={"project": str(project.path)})
        assert response.status_code == 200
        data = response.json()
        assert data["path"] == str(project.path / ".snodo" / "protocol.yml")
        assert data["execution"]["base_branch"] == base_branch
        payloads.append(data)

    first_before = paths[0].read_text(encoding="utf-8")
    edit = {"section": "execution", "field": "max_recovery_depth", "value": 5}
    saved = client.post(
        "/api/protocol/save",
        json={
            "project": str(projects[1].path),
            "etag": payloads[1]["etag"],
            "edits": [edit],
            "page_token": payloads[1]["page_token"],
        },
    )
    assert saved.status_code == 200
    assert yaml.safe_load(paths[0].read_text(encoding="utf-8"))["execution"]["max_recovery_depth"] == 3
    assert paths[0].read_text(encoding="utf-8") == first_before
    assert yaml.safe_load(paths[1].read_text(encoding="utf-8"))["execution"]["max_recovery_depth"] == 5

    unknown = str(tmp_path / "missing")
    unknown_name = client.get("/api/protocol", params={"project": "unknown"})
    unknown_path = client.get("/api/protocol", params={"project": unknown})
    assert unknown_path.status_code == 404
    assert unknown_path.json() == unknown_name.json()
    refused_save = client.post(
        "/api/protocol/save",
        json={
            "project": unknown,
            "etag": payloads[1]["etag"],
            "edits": [edit],
            "page_token": payloads[1]["page_token"],
        },
    )
    assert refused_save.status_code == 404
    assert refused_save.json() == unknown_name.json()
