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
