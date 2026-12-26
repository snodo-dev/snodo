"""Bounded listing of rotated audit log archives.

Rotation moves the active log to ``<log name>.<year>-w<week>`` with an
optional ``.<n>`` suffix when that name already exists. This module finds
those archives without reading their contents.
"""

from __future__ import annotations

import re
import stat
from pathlib import Path

#: Most rotated archives a caller may list, newest first.
MAX_AUDIT_ARCHIVES = 3


def list_audit_archives(
    log_path: str | Path,
    since: float | None = None,
    *,
    limit: int = MAX_AUDIT_ARCHIVES,
) -> list[Path]:
    """Return rotated archives of *log_path*, newest first.

    Only names of the form ``<log name>.<year>-w<week>[.<n>]`` match. When
    *since* is given, archives whose modification time is earlier than that
    epoch-seconds bound are skipped. The result is capped at
    :data:`MAX_AUDIT_ARCHIVES`, and *limit* may request fewer. I/O failures
    yield an empty list or skip the offending entry.
    """
    log_path = Path(log_path)
    pattern = re.compile(
        re.escape(log_path.name) + r"\.(\d{4})-w(\d{2})(?:\.(\d+))?$"
    )
    cap = min(max(limit, 0), MAX_AUDIT_ARCHIVES)
    if cap == 0:
        return []

    try:
        entries = list(log_path.parent.iterdir())
    except OSError:
        return []

    archives: list[tuple[int, int, int, Path]] = []
    for path in entries:
        match = pattern.fullmatch(path.name)
        if match is None:
            continue
        key = (int(match[1]), int(match[2]), int(match[3] or 0))
        try:
            info = path.stat()
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        if since is not None and info.st_mtime < since:
            continue
        archives.append((key[0], key[1], key[2], path))

    archives.sort(key=lambda item: item[:3], reverse=True)
    return [path for *_, path in archives[:cap]]
