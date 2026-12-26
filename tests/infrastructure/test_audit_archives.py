"""Tests for bounded listing of rotated audit archives."""

import os
from pathlib import Path

from snodo.infrastructure.audit_archives import (
    MAX_AUDIT_ARCHIVES,
    list_audit_archives,
)


def _touch(path: Path, mtime: float | None = None) -> Path:
    path.write_text("", encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def test_cap_constant_is_importable():
    assert MAX_AUDIT_ARCHIVES == 3


def test_newest_first_across_year_boundary_and_suffix(tmp_path):
    log = tmp_path / "audit.log"
    _touch(tmp_path / "audit.log.2025-w52")
    _touch(tmp_path / "audit.log.2026-w01")
    _touch(tmp_path / "audit.log.2026-w01.1")

    result = list_audit_archives(log)

    assert result == [
        tmp_path / "audit.log.2026-w01.1",
        tmp_path / "audit.log.2026-w01",
        tmp_path / "audit.log.2025-w52",
    ]


def test_non_archive_names_are_ignored(tmp_path):
    log = tmp_path / "audit.log"
    _touch(tmp_path / "audit.log.2026-w42")
    _touch(tmp_path / "audit.log.lock")
    _touch(tmp_path / "audit.log.test-polluted")
    _touch(tmp_path / "audit.log.2026-w4")
    _touch(tmp_path / "audit.log.2026-w042")
    _touch(tmp_path / "other.log.2026-w99")

    assert list_audit_archives(log) == [tmp_path / "audit.log.2026-w42"]


def test_cap_is_three_with_more_archives_present(tmp_path):
    log = tmp_path / "audit.log"
    for week in range(40, 51):
        _touch(tmp_path / f"audit.log.2026-w{week:02d}")

    result = list_audit_archives(log)

    assert len(result) == 3
    assert result == [
        tmp_path / "audit.log.2026-w50",
        tmp_path / "audit.log.2026-w49",
        tmp_path / "audit.log.2026-w48",
    ]
    assert list_audit_archives(log, limit=2) == result[:2]


def test_since_skips_older_archives_before_cap(tmp_path):
    log = tmp_path / "audit.log"
    _touch(tmp_path / "audit.log.2026-w41", 1_000)
    _touch(tmp_path / "audit.log.2026-w42", 2_000)
    _touch(tmp_path / "audit.log.2026-w43", 3_000)
    _touch(tmp_path / "audit.log.2026-w44", 4_000)

    result = list_audit_archives(log, since=2_000)

    assert result == [
        tmp_path / "audit.log.2026-w44",
        tmp_path / "audit.log.2026-w43",
        tmp_path / "audit.log.2026-w42",
    ]


def test_missing_directory_returns_empty_list(tmp_path):
    log = tmp_path / "missing" / "audit.log"

    assert list_audit_archives(log) == []
