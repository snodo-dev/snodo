"""Tests for opencode discovery for the orchestrator chat."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from snodo.coders import availability
from snodo.coders.opencode_cli_adapter import OpenCodeCLIAdapter
from snodo.web import chat_opencode
from snodo.web.chat_opencode import detect_chat_opencode

SAFE_KEYS = {"found", "version", "major", "supported", "message"}


def _fake_opencode(tmp_path: Path, output: str) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    executable = bin_dir / "opencode"
    executable.write_text(
        "#!/bin/sh\n" + (f"printf '%s\\n' '{output}'\n" if output else "exit 0\n"),
        encoding="utf-8",
    )
    executable.chmod(0o755)
    return executable


def _use_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))


def test_not_found_reports_install_hint(tmp_path, monkeypatch) -> None:
    _use_path(monkeypatch, tmp_path)
    result = detect_chat_opencode()

    assert result.found is False
    assert result.path == ""
    assert result.version == ""
    assert result.major is None
    assert result.supported is False
    assert result.message == OpenCodeCLIAdapter.install_hint
    assert "Install opencode" in result.message


def test_found_version_2_is_supported(tmp_path, monkeypatch) -> None:
    executable = _fake_opencode(tmp_path, "opencode v2.6.4")
    _use_path(monkeypatch, tmp_path)
    result = detect_chat_opencode()

    assert result.found is True
    assert result.path == str(executable)
    assert result.version == "opencode v2.6.4"
    assert result.major == 2
    assert result.supported is True
    assert result.message == ""


def test_newer_major_is_supported(tmp_path, monkeypatch) -> None:
    _fake_opencode(tmp_path, "opencode 3.0.1")
    _use_path(monkeypatch, tmp_path)
    result = detect_chat_opencode()

    assert result.found is True
    assert result.major == 3
    assert result.supported is True
    assert result.message == ""


def test_found_version_1_is_unsupported_and_mentions_version_2(
    tmp_path, monkeypatch
) -> None:
    executable = _fake_opencode(tmp_path, "1.14.3")
    _use_path(monkeypatch, tmp_path)
    result = detect_chat_opencode()

    assert result.found is True
    assert result.path == str(executable)
    assert result.major == 1
    assert result.supported is False
    assert "version 2" in result.message
    assert "2 or later" in result.message
    assert "coder path is unaffected" in result.message
    assert str(executable) not in result.message


@pytest.mark.parametrize("reported", ["", "unknown"])
def test_unreadable_version_is_unsupported_not_coder_default_1(
    tmp_path, monkeypatch, reported
) -> None:
    _fake_opencode(tmp_path, reported)
    _use_path(monkeypatch, tmp_path)
    result = detect_chat_opencode()

    assert result.found is True
    assert result.major is None
    assert result.supported is False
    assert "version 2" in result.message
    assert "coder path is unaffected" in result.message


def test_uses_shared_helpers_and_probes_version_once(tmp_path, monkeypatch) -> None:
    executable = _fake_opencode(tmp_path, "2.6.4")
    _use_path(monkeypatch, tmp_path)
    calls = []
    real_read = availability.read_binary_version

    def read(path, version_args=("--version",)):
        calls.append((path, version_args))
        return real_read(path, version_args)

    monkeypatch.setattr(availability, "read_binary_version", read)
    result = detect_chat_opencode()

    assert calls == [(str(executable), OpenCodeCLIAdapter.version_args)]
    assert result.supported is True


def test_read_failure_never_raises_and_remains_unsupported(monkeypatch) -> None:
    monkeypatch.setattr(availability, "check_coder_available", lambda _name: None)
    monkeypatch.setattr(chat_opencode.shutil, "which", lambda _name: "/bin/opencode")

    def fail(*_args, **_kwargs):
        raise RuntimeError("probe failed")

    monkeypatch.setattr(availability, "read_binary_version", fail)
    result = detect_chat_opencode()

    assert result.found is True
    assert result.major is None
    assert result.supported is False
    assert "version 2" in result.message
    assert "/bin/opencode" not in result.message


def test_availability_failure_never_raises(monkeypatch) -> None:
    def fail(_name):
        raise RuntimeError("which failed")

    monkeypatch.setattr(availability, "check_coder_available", fail)
    result = detect_chat_opencode()

    assert result.found is False
    assert result.supported is False
    assert result.message == OpenCodeCLIAdapter.install_hint


def test_result_is_immutable_and_dashboard_safe_mapping_omits_path(
    tmp_path, monkeypatch
) -> None:
    executable = _fake_opencode(tmp_path, "opencode v2.6.4")
    _use_path(monkeypatch, tmp_path)
    result = detect_chat_opencode()
    mapping = result.to_mapping()

    assert result.path == str(executable)
    assert set(mapping) == SAFE_KEYS
    assert "path" not in mapping
    assert str(executable) not in str(mapping)
    assert mapping == result.dashboard_safe()
    assert mapping == result.to_dict()
    assert result.to_mapping() is not mapping

    with pytest.raises(FrozenInstanceError):
        result.supported = False
