"""Tests for the terminal dashboard's read-only protocol snapshot."""

from pathlib import Path

import yaml

from snodo import protocol_store
from snodo.dashboard.protocol_snapshot import protocol_snapshot
from snodo.protocol_validation import validate_protocol
from snodo.web.protocol import protocol_view
from snodo.web.projects import Project


def _repository_protocol():
    source = (Path(__file__).resolve().parents[2] / ".snodo" / "protocol.yml").read_text(
        encoding="utf-8")
    return yaml.safe_load(source)


def _valid_protocol():
    protocol = _repository_protocol()
    producer = protocol["modes"][0]
    producer["concurrency"] = 1
    producer["validators"] = ["security", "architecture"]
    second = dict(producer)
    second.update(mode_id="reviewer", name="Reviewer", tools=["read"],
                  validators=["architecture"])
    protocol["modes"] = [producer, second]
    unused = dict(protocol["validators"][0])
    unused.update(validator_id="unused", criteria=["Not assigned to a mode"])
    protocol["validators"].append(unused)
    protocol["initial_mode"] = "producer"
    return yaml.safe_dump(protocol, sort_keys=False)


def _write_protocol(tmp_path, source):
    path = tmp_path / ".snodo" / "protocol.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


def _tree_state(root):
    return {
        str(path.relative_to(root)): (path.read_bytes() if path.is_file() else None)
        for path in sorted(root.rglob("*"))
    }


def test_valid_protocol_matches_web_view_shape_and_values(tmp_path):
    _write_protocol(tmp_path, _valid_protocol())
    view = protocol_view(Project("demo", tmp_path))
    result = protocol_snapshot(tmp_path)
    assert set(result) == {"protocol", "modes", "validators", "execution"}
    assert result == {
        key: view[key] for key in ("protocol", "modes", "validators", "execution")
    }
    assert set(result["protocol"]) == {
        "id", "name", "version", "initial_mode", "effective_delivery",
        "disagreement_policy",
    }
    assert set(result["execution"]) == {
        "max_retries", "branch_ttl_days", "max_recovery_depth",
        "max_total_fix_attempts", "branch_prefix", "base_branch", "delivery",
        "auto_merge", "parallel_runs", "non_blocking",
    }
    assert result["validators"][-1]["modes"] == []


def test_accepts_string_project_root(tmp_path):
    _write_protocol(tmp_path, _valid_protocol())
    assert protocol_snapshot(str(tmp_path)) == protocol_snapshot(tmp_path)


def test_missing_file_returns_generic_error(tmp_path, capsys):
    result = protocol_snapshot(tmp_path)
    assert result == {"error": "Protocol file not found or could not be read."}
    assert capsys.readouterr() == ("", "")


def test_invalid_file_returns_generic_error(tmp_path, capsys):
    path = _write_protocol(tmp_path, "protocol_id: [")
    result = protocol_snapshot(tmp_path)
    assert result == {"error": "Protocol file is invalid."}
    assert str(path) not in str(result)
    assert capsys.readouterr() == ("", "")

    path.write_text("not: a valid protocol\n", encoding="utf-8")
    assert protocol_snapshot(tmp_path) == {"error": "Protocol file is invalid."}
    assert capsys.readouterr() == ("", "")


def test_load_protocol_failure_returns_generic_error(tmp_path, capsys):
    protocol = _repository_protocol()
    duplicate = {"role_id": "dup", "name": "Duplicate"}
    protocol["roles"] = [duplicate, dict(duplicate)]
    path = _write_protocol(tmp_path, yaml.safe_dump(protocol, sort_keys=False))
    assert validate_protocol(path) == []
    assert protocol_snapshot(tmp_path) == {"error": "Protocol file is invalid."}
    assert str(path) not in str(protocol_snapshot(tmp_path))
    assert capsys.readouterr() == ("", "")


def test_well_formedness_warning_is_suppressed(tmp_path, capsys):
    protocol = {
        "protocol_id": "warned",
        "name": "Warned protocol",
        "modes": [{"mode_id": "work", "name": "Work"}],
        "validators": [
            {"validator_id": "one", "validator_type": "quality"},
            {"validator_id": "two", "validator_type": "architecture"},
        ],
        "disagreement_policy": "quorum",
        "initial_mode": "work",
    }
    _write_protocol(tmp_path, yaml.safe_dump(protocol, sort_keys=False))
    result = protocol_snapshot(tmp_path)
    assert result["protocol"]["id"] == "warned"
    assert capsys.readouterr() == ("", "")


def test_free_form_fields_never_appear(tmp_path):
    sentinel = "SENTINEL-FREE-FORM-VALUE"
    protocol = _repository_protocol()
    protocol["metadata"] = {"owner": sentinel}
    protocol["modes"][0]["coder_config"] = {"model": sentinel}
    protocol["validators"][0]["tooling"] = {"test_command": sentinel}
    protocol["validators"][0]["validator_tools"] = [
        {"name": "lookup", "options": {"query": sentinel}}
    ]
    protocol["integrations"] = [
        {"category": "trackers", "plugin": "jira", "name": "default",
         "settings": {"token": sentinel}}
    ]
    _write_protocol(tmp_path, yaml.safe_dump(protocol, sort_keys=False))
    result = protocol_snapshot(tmp_path)
    assert "protocol" in result
    assert sentinel not in repr(result)


def test_snapshot_is_read_only_and_leaves_directory_unchanged(tmp_path, monkeypatch,
                                                           capsys):
    path = _write_protocol(tmp_path, _valid_protocol())
    before = _tree_state(tmp_path)
    original_bytes = path.read_bytes()

    for name in ("preview_protocol", "write_protocol", "backup_protocol",
                 "restore_protocol"):
        def fail(*args, _name=name, **kwargs):
            raise AssertionError(f"{_name} must not be called")
        monkeypatch.setattr(protocol_store, name, fail)

    result = protocol_snapshot(tmp_path)
    assert "protocol" in result
    assert path.read_bytes() == original_bytes
    assert _tree_state(tmp_path) == before
    assert capsys.readouterr() == ("", "")
