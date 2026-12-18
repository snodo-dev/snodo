"""Tests for the shared protocol read, preview, and atomic write store."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from snodo import protocol_store


def _setup(tmp_path: Path):
    text = (Path(__file__).resolve().parents[1] / ".snodo" / "protocol.yml").read_text(
        encoding="utf-8"
    )
    path = tmp_path / ".snodo" / "protocol.yml"
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    project = SimpleNamespace(path=tmp_path)
    validator = yaml.safe_load(text)["validators"][0]
    edits = [{"validator_id": validator["validator_id"], "phase": "post_execute"}]
    return project, path, text, edits


def test_read_protocol_returns_text_and_etag(tmp_path):
    project, path, text, _ = _setup(tmp_path)
    current = protocol_store.read_protocol(project)
    assert current.path == path
    assert current.text == text
    assert current.etag == hashlib.sha256(path.read_bytes()).hexdigest()


def test_preview_writes_nothing(tmp_path):
    project, path, original, edits = _setup(tmp_path)
    etag = hashlib.sha256(path.read_bytes()).hexdigest()
    result = protocol_store.preview_protocol(project, etag, edits)
    assert result["valid"]
    assert result["changes"]
    assert "--- .snodo/protocol.yml" in result["diff"]
    assert yaml.safe_load(result["text"])["validators"][0]["evaluation_phase"] == "post_execute"
    assert path.read_text(encoding="utf-8") == original


def test_preview_and_write_reject_etag_mismatch(tmp_path):
    project, path, original, edits = _setup(tmp_path)
    path.write_text(original + "\n# external change\n", encoding="utf-8")
    stale = hashlib.sha256(original.encode("utf-8")).hexdigest()
    with pytest.raises(protocol_store.ProtocolEtagMismatch):
        protocol_store.preview_protocol(project, stale, edits)
    with pytest.raises(protocol_store.ProtocolEtagMismatch):
        protocol_store.write_protocol(project, stale, original)
    assert path.read_text(encoding="utf-8") == original + "\n# external change\n"


def test_preview_rejects_invalid_edit(tmp_path):
    project, path, original, _ = _setup(tmp_path)
    etag = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(protocol_store.ProtocolEditError):
        protocol_store.preview_protocol(
            project, etag, [{"validator_id": "missing", "phase": "post_execute"}]
        )
    assert path.read_text(encoding="utf-8") == original


def test_preview_returns_invalid_result_without_writing(tmp_path):
    project, path, original, _ = _setup(tmp_path)
    etag = hashlib.sha256(path.read_bytes()).hexdigest()
    validator_id = yaml.safe_load(original)["validators"][0]["validator_id"]
    result = protocol_store.preview_protocol(
        project,
        etag,
        [{"validator_id": validator_id, "severity_cap": "not-a-severity"}],
    )
    assert result["valid"] is False
    assert result["findings"]
    assert result["changes"]
    assert path.read_text(encoding="utf-8") == original


def test_write_protocol_replaces_file_atomically(tmp_path, monkeypatch):
    project, path, original, edits = _setup(tmp_path)
    etag = hashlib.sha256(path.read_bytes()).hexdigest()
    preview = protocol_store.preview_protocol(project, etag, edits)
    real_replace = os.replace
    observations = []

    def observe_replace(source, destination):
        assert Path(destination) == path
        observations.append(
            (path.read_text(encoding="utf-8"), Path(source).read_text(encoding="utf-8"))
        )
        real_replace(source, destination)

    monkeypatch.setattr(protocol_store.os, "replace", observe_replace)
    protocol_store.write_protocol(project, etag, preview["text"])
    assert len(observations) == 1
    before, complete_temp = observations[0]
    assert before == original
    assert complete_temp == preview["text"]
    assert path.read_text(encoding="utf-8") == preview["text"]
    assert (
        yaml.safe_load(path.read_text(encoding="utf-8"))["validators"][0]["evaluation_phase"]
        == "post_execute"
    )


def test_backup_protocol_names_and_avoids_collisions(tmp_path, monkeypatch):
    project, path, original, _ = _setup(tmp_path)
    monkeypatch.setattr(protocol_store, "_utc_timestamp", lambda: "20261217T233000Z")
    first = protocol_store.backup_protocol(project)
    second = protocol_store.backup_protocol(project)
    third = protocol_store.backup_protocol(project)
    assert first == "protocol.yml.bak-20261217T233000Z"
    assert second == "protocol.yml.bak-20261217T233000Z-1"
    assert third == "protocol.yml.bak-20261217T233000Z-2"
    for name in (first, second, third):
        assert (path.parent / name).read_text(encoding="utf-8") == original
    assert path.read_text(encoding="utf-8") == original


def test_list_protocol_backups_newest_first_and_only_matching_files(tmp_path):
    project, path, original, _ = _setup(tmp_path)
    folder = path.parent
    names = [
        "protocol.yml.bak-20261217T232900Z",
        "protocol.yml.bak-20261217T233000Z",
        "protocol.yml.bak-20261217T231000Z",
    ]
    timestamps = [1000, 3000, 2000]
    for name, stamp in zip(names, timestamps):
        backup = folder / name
        backup.write_text(original + f"\n# {stamp}\n", encoding="utf-8")
        os.utime(backup, (stamp, stamp))
    (folder / "protocol.yml.bak-not-a-timestamp").write_text("ignored", encoding="utf-8")
    (folder / "protocol.yml.bak-20261217T233000Z.extra").write_text("ignored", encoding="utf-8")
    (folder / "other.txt").write_text("ignored", encoding="utf-8")

    backups = protocol_store.list_protocol_backups(project)
    assert [item["name"] for item in backups] == [names[1], names[2], names[0]]
    assert all(set(item) == {"name", "size", "modified"} for item in backups)
    assert backups[0]["size"] == (folder / names[1]).stat().st_size
    assert backups[0]["modified"].endswith("+00:00")


def test_restore_rejects_backup_name_with_path_separator(tmp_path):
    project, path, original, _ = _setup(tmp_path)
    etag = hashlib.sha256(path.read_bytes()).hexdigest()
    outside = tmp_path / "protocol.yml.bak-20261217T233000Z"
    outside.write_text(original + "\n# outside\n", encoding="utf-8")
    for name in (
        "../protocol.yml.bak-20261217T233000Z",
        "sub/protocol.yml.bak-20261217T233000Z",
        "..\\protocol.yml.bak-20261217T233000Z",
    ):
        with pytest.raises(protocol_store.ProtocolBackupNameError):
            protocol_store.restore_protocol(project, name, etag)
    assert path.read_text(encoding="utf-8") == original


def test_restore_rejects_stale_etag(tmp_path):
    project, path, original, _ = _setup(tmp_path)
    backup_name = "protocol.yml.bak-20261217T232900Z"
    (path.parent / backup_name).write_text(original + "\n# restored\n", encoding="utf-8")
    stale_etag = hashlib.sha256(path.read_bytes()).hexdigest()
    edited = original + "\n# external change\n"
    path.write_text(edited, encoding="utf-8")
    with pytest.raises(protocol_store.ProtocolEtagMismatch):
        protocol_store.restore_protocol(project, backup_name, stale_etag)
    assert path.read_text(encoding="utf-8") == edited
    assert [item["name"] for item in protocol_store.list_protocol_backups(project)] == [backup_name]


def test_restore_refuses_invalid_backup(tmp_path):
    project, path, original, _ = _setup(tmp_path)
    backup_name = "protocol.yml.bak-20261217T232900Z"
    (path.parent / backup_name).write_text("invalid: [not a protocol\n", encoding="utf-8")
    etag = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(protocol_store.ProtocolBackupInvalid):
        protocol_store.restore_protocol(project, backup_name, etag)
    assert path.read_text(encoding="utf-8") == original
    assert [item["name"] for item in protocol_store.list_protocol_backups(project)] == [backup_name]


def test_restore_replaces_protocol_and_backs_up_replaced_file(tmp_path):
    project, path, original, _ = _setup(tmp_path)
    backup_name = "protocol.yml.bak-20261217T232900Z"
    restored = original + "\n# restored from backup\n"
    (path.parent / backup_name).write_text(restored, encoding="utf-8")
    etag = hashlib.sha256(path.read_bytes()).hexdigest()
    replaced_backup = protocol_store.restore_protocol(project, backup_name, etag)
    assert path.read_text(encoding="utf-8") == restored
    names = [item["name"] for item in protocol_store.list_protocol_backups(project)]
    assert replaced_backup in names
    assert replaced_backup != backup_name
    assert (path.parent / replaced_backup).read_text(encoding="utf-8") == original
