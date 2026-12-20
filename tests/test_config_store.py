"""Tests for the guarded shared user-config read, preview, backup and write store."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path

import pytest
import yaml

from snodo import config_store


SECRETS = (
    "sk-nearby-provider-secret",
    "https://secret-endpoint.invalid/v1",
    "https://hooks.secret.invalid/abc123",
    "alerts-secret@example.invalid",
)


def _config_text() -> str:
    return (
        "# keep this comment\n"
        "model: demo\n"
        "llm:\n"
        "  coder:\n"
        "    max_tool_turns: 6  # keep inline\n"
        "    timeout_seconds: 1800\n"
        "  validator:\n"
        "    max_tool_turns: 4\n"
        "providers:\n"
        "  openai:\n"
        f"    api_key: {SECRETS[0]}\n"
        f"    base_url: {SECRETS[1]}\n"
        "notifications:\n"
        "  targets:\n"
        f"    - url: {SECRETS[2]}\n"
        f"      address: {SECRETS[3]}\n"
    )


def _write_config(tmp_path: Path, text: str | None = None) -> tuple[Path, str]:
    path = tmp_path / "config.yml"
    content = _config_text() if text is None else text
    path.write_text(content, encoding="utf-8")
    return path, content


def _etag(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_read_config_file_returns_path_text_and_etag(tmp_path):
    path, text = _write_config(tmp_path)
    current = config_store.read_config_file(tmp_path)
    assert current.path == path
    assert current.text == text
    assert current.etag == hashlib.sha256(path.read_bytes()).hexdigest()


def test_read_config_file_respects_snodo_home(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    path, text = _write_config(tmp_path)
    current = config_store.read_config_file()
    assert current.path == path
    assert current.text == text


def test_missing_config_file_hashes_empty_content(tmp_path):
    current = config_store.read_config_file(tmp_path)
    assert current.path == tmp_path / "config.yml"
    assert current.text == ""
    assert current.etag == hashlib.sha256(b"").hexdigest()


def test_preview_is_non_writing_and_diff_is_context_free(tmp_path):
    path, original = _write_config(tmp_path)
    result = config_store.preview_config(
        _etag(original),
        [{"path": "llm.coder.max_tool_turns", "value": 12}],
        config_dir=tmp_path,
    )
    assert result["valid"] is True
    assert result["findings"] == []
    assert result["changes"] == [
        {"path": "llm.coder.max_tool_turns", "before": 6, "after": 12}
    ]
    assert path.read_text(encoding="utf-8") == original
    diff = result["diff"]
    assert "--- config.yml\n" in diff
    assert "+++ config.yml\n" in diff
    assert str(tmp_path) not in diff
    assert "-    max_tool_turns: 6  # keep inline\n" in diff
    assert "+    max_tool_turns: 12  # keep inline\n" in diff
    assert "# keep this comment" not in diff
    assert "timeout_seconds" not in diff
    assert "model: demo" not in diff
    assert "providers:" not in diff
    for secret in SECRETS:
        assert secret not in diff
        assert secret not in json.dumps(result["changes"])


def test_preview_never_leaks_secrets_in_diff_findings_changes_or_errors(tmp_path):
    path, original = _write_config(tmp_path)
    result = config_store.preview_config(
        _etag(original),
        [{"path": "llm.coder.max_tool_turns", "value": 15}],
        config_dir=tmp_path,
    )
    for secret in SECRETS:
        assert secret not in result["diff"]
        assert secret not in json.dumps(result["findings"])
        assert secret not in json.dumps(result["changes"])
    with pytest.raises(config_store.ConfigEditError) as error:
        config_store.preview_config(
            _etag(original),
            [{"path": "llm.coder.model", "value": 15}],
            config_dir=tmp_path,
        )
    for secret in SECRETS:
        assert secret not in str(error.value)


def test_preview_invalid_candidate_returns_safe_findings(tmp_path):
    secret_value = "invalid-secret-objective-value"
    secret_key = "sk-invalid-candidate-secret"
    text = (
        "model_selection:\n"
        "  selector: not-a-selector\n"
        f"  objective: {secret_value}\n"
        "cloud:\n"
        f"  api_key: {secret_key}\n"
        "llm:\n"
        "  coder:\n"
        "    max_tool_turns: 6\n"
    )
    path, _ = _write_config(tmp_path, text)
    result = config_store.preview_config(
        _etag(text),
        [{"path": "llm.coder.max_tool_turns", "value": 8}],
        config_dir=tmp_path,
    )
    assert result["valid"] is False
    assert result["findings"]
    serialized = json.dumps(result["findings"])
    assert secret_value not in serialized
    assert secret_key not in serialized
    assert str(tmp_path) not in serialized
    assert result["changes"] == [
        {"path": "llm.coder.max_tool_turns", "before": 6, "after": 8}
    ]
    assert path.read_text(encoding="utf-8") == text


def test_preview_rejects_stale_etag(tmp_path):
    path, original = _write_config(tmp_path)
    path.write_text(original + "# external\n", encoding="utf-8")
    with pytest.raises(config_store.ConfigEtagMismatch) as error:
        config_store.preview_config(
            _etag(original),
            [{"path": "llm.coder.max_tool_turns", "value": 9}],
            config_dir=tmp_path,
        )
    assert str(error.value) == "Config file changed on disk."


def test_edit_preserves_unrelated_lines_and_secrets_byte_for_byte(tmp_path):
    path, original = _write_config(tmp_path)
    result = config_store.preview_config(
        _etag(original),
        [{"path": "llm.coder.max_tool_turns", "value": 11}],
        config_dir=tmp_path,
    )
    updated = result["text"]
    assert updated == original.replace(
        "    max_tool_turns: 6  # keep inline\n",
        "    max_tool_turns: 11  # keep inline\n",
        1,
    )
    for secret in SECRETS:
        assert secret in updated
    config_store.write_config(_etag(original), updated, config_dir=tmp_path)
    assert path.read_text(encoding="utf-8") == updated


def test_missing_file_preview_and_save_creates_0600_file(tmp_path):
    current = config_store.read_config_file(tmp_path)
    result = config_store.preview_config(
        current.etag,
        [{"path": "llm.coder.max_tool_turns", "value": 9}],
        config_dir=tmp_path,
    )
    assert result["valid"] is True
    assert not current.path.exists()
    config_store.write_config(current.etag, result["text"], config_dir=tmp_path)
    assert current.path.read_text(encoding="utf-8") == result["text"]
    assert stat.S_IMODE(current.path.stat().st_mode) == 0o600
    assert yaml.safe_load(result["text"])["llm"]["coder"]["max_tool_turns"] == 9


def test_write_config_uses_same_directory_temp_and_owner_only_modes(tmp_path, monkeypatch):
    path, original = _write_config(tmp_path)
    preview = config_store.preview_config(
        _etag(original),
        [{"path": "llm.coder.max_tool_turns", "value": 10}],
        config_dir=tmp_path,
    )
    real_replace = os.replace
    observations = []

    def observe_replace(source, destination):
        observations.append(
            (
                Path(source),
                Path(destination),
                stat.S_IMODE(Path(source).stat().st_mode),
                Path(source).read_text(encoding="utf-8"),
                path.read_text(encoding="utf-8"),
            )
        )
        real_replace(source, destination)

    monkeypatch.setattr(config_store.os, "replace", observe_replace)
    config_store.write_config(_etag(original), preview["text"], config_dir=tmp_path)
    assert len(observations) == 1
    source, destination, mode, temp_text, before = observations[0]
    assert source.parent == path.parent
    assert destination == path
    assert mode == 0o600
    assert temp_text == preview["text"]
    assert before == original
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_stale_write_raises_mismatch_and_does_not_write(tmp_path):
    path, original = _write_config(tmp_path)
    external = original + "# external change\n"
    path.write_text(external, encoding="utf-8")
    with pytest.raises(config_store.ConfigEtagMismatch) as error:
        config_store.write_config(
            _etag(original),
            original.replace("max_tool_turns: 6", "max_tool_turns: 9"),
            config_dir=tmp_path,
        )
    assert str(error.value) == "Config file changed on disk."
    assert path.read_text(encoding="utf-8") == external
    assert list(tmp_path.glob(".config.yml.*")) == []


def test_write_rechecks_etag_immediately_before_replacement(tmp_path, monkeypatch):
    path, original = _write_config(tmp_path)
    candidate = original.replace("max_tool_turns: 6", "max_tool_turns: 9")
    external = original + "# changed during save\n"
    real_fsync = os.fsync
    changed = []

    def change_during_write(fd):
        real_fsync(fd)
        if not changed:
            changed.append(True)
            path.write_text(external, encoding="utf-8")

    monkeypatch.setattr(config_store.os, "fsync", change_during_write)
    with pytest.raises(config_store.ConfigEtagMismatch) as error:
        config_store.write_config(_etag(original), candidate, config_dir=tmp_path)
    assert str(error.value) == "Config file changed on disk."
    assert path.read_text(encoding="utf-8") == external
    assert list(tmp_path.glob(".config.yml.*")) == []


def test_write_failure_is_generic(tmp_path, monkeypatch):
    path, original = _write_config(tmp_path)

    def fail_replace(source, destination):
        raise OSError(f"cannot replace {path} secret-value")

    monkeypatch.setattr(config_store.os, "replace", fail_replace)
    with pytest.raises(config_store.ConfigWriteError) as error:
        config_store.write_config(_etag(original), original, config_dir=tmp_path)
    assert str(error.value) == config_store.CONFIG_WRITE_ERROR
    assert str(tmp_path) not in str(error.value)
    assert "secret-value" not in str(error.value)
    assert path.read_text(encoding="utf-8") == original
    assert list(tmp_path.glob(".config.yml.*")) == []


def test_backup_is_owner_only_and_avoids_collisions(tmp_path, monkeypatch):
    path, original = _write_config(tmp_path)
    monkeypatch.setattr(config_store, "_utc_timestamp", lambda: "20261219T213000Z")
    first = config_store.backup_config(tmp_path)
    second = config_store.backup_config(tmp_path)
    third = config_store.backup_config(tmp_path)
    assert first == "config.yml.bak-20261219T213000Z"
    assert second == "config.yml.bak-20261219T213000Z-1"
    assert third == "config.yml.bak-20261219T213000Z-2"
    for name in (first, second, third):
        backup = path.parent / name
        assert backup.read_text(encoding="utf-8") == original
        assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert path.read_text(encoding="utf-8") == original


def test_backup_returns_none_and_creates_nothing_when_config_missing(tmp_path):
    assert config_store.backup_config(tmp_path) is None
    assert list(tmp_path.iterdir()) == []


def test_read_errors_are_generic(tmp_path, monkeypatch):
    path, _ = _write_config(tmp_path)
    path.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(config_store.ConfigReadError) as error:
        config_store.read_config_file(tmp_path)
    assert str(error.value) == config_store.CONFIG_READ_ERROR
    assert str(tmp_path) not in str(error.value)

    def fail_read(self):
        raise OSError(f"secret path {self} secret-content")

    monkeypatch.setattr(Path, "read_bytes", fail_read)
    with pytest.raises(config_store.ConfigReadError) as error:
        config_store.read_config_file(tmp_path)
    assert str(error.value) == config_store.CONFIG_READ_ERROR
    assert "secret" not in str(error.value).lower()
    assert str(tmp_path) not in str(error.value)
    with pytest.raises(config_store.ConfigReadError) as error:
        config_store.backup_config(tmp_path)
    assert str(error.value) == config_store.CONFIG_READ_ERROR
    assert "secret" not in str(error.value).lower()


def test_backup_prunes_to_five_newest_timestamped_copies(tmp_path, monkeypatch):
    path, _ = _write_config(tmp_path)
    stamps = iter(f"20261219T21300{index}Z" for index in range(7))
    monkeypatch.setattr(config_store, "_utc_timestamp", lambda: next(stamps))
    created = []
    for index in range(7):
        content = f"# version {index}\n" + _config_text()
        path.write_text(content, encoding="utf-8")
        name = config_store.backup_config(tmp_path)
        assert name == f"config.yml.bak-20261219T21300{index}Z"
        created.append(name)
    remaining = sorted(entry.name for entry in tmp_path.glob("config.yml.bak-*"))
    assert remaining == sorted(created[-5:])
    for old in created[:-5]:
        assert not (tmp_path / old).exists()
    newest = tmp_path / created[-1]
    assert newest.read_text(encoding="utf-8") == "# version 6\n" + _config_text()
    for name in created[-5:]:
        assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600
    assert path.read_text(encoding="utf-8") == "# version 6\n" + _config_text()


def test_backup_pruning_leaves_unrelated_files_and_directories(tmp_path, monkeypatch):
    path, _ = _write_config(tmp_path)
    unrelated_file = tmp_path / "config.yml.bak-manual"
    unrelated_file.write_text("keep me", encoding="utf-8")
    other_tool = tmp_path / "other.yml.bak-20200101T000000Z"
    other_tool.write_text("other tool", encoding="utf-8")
    notes = tmp_path / "notes.txt"
    notes.write_text("notes", encoding="utf-8")
    matching_directory = tmp_path / "config.yml.bak-20200101T000000Z"
    matching_directory.mkdir()
    stamps = iter(f"20261219T22000{index}Z" for index in range(7))
    monkeypatch.setattr(config_store, "_utc_timestamp", lambda: next(stamps))
    for index in range(7):
        path.write_text(f"# content {index}\n" + _config_text(), encoding="utf-8")
        config_store.backup_config(tmp_path)
    assert path.exists()
    assert unrelated_file.read_text(encoding="utf-8") == "keep me"
    assert other_tool.read_text(encoding="utf-8") == "other tool"
    assert notes.read_text(encoding="utf-8") == "notes"
    assert matching_directory.is_dir()
    assert len(list(tmp_path.glob("config.yml.bak-20261219*"))) == 5


def test_backup_prune_failure_is_best_effort(tmp_path, monkeypatch):
    path, original = _write_config(tmp_path)
    stamps = iter(f"20261219T23000{index}Z" for index in range(6))
    monkeypatch.setattr(config_store, "_utc_timestamp", lambda: next(stamps))
    for index in range(5):
        config_store.backup_config(tmp_path)
    name = f"config.yml.bak-20261219T23000{5}Z"
    monkeypatch.setattr(config_store.os, "unlink", lambda _target: (_ for _ in ()).throw(OSError("no")))
    created = config_store.backup_config(tmp_path)
    assert created == name
    assert (tmp_path / name).read_text(encoding="utf-8") == original
    assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600
