"""Read, preview, back up, and atomically save the user config file.

This module holds the config preview and write logic without any web imports
so the dashboard can share it. It edits only the allowlisted scalar settings
and never includes config content in diffs, findings, or error messages.
"""

from __future__ import annotations

import difflib
import hashlib
import hmac
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from snodo.config import ConfigManager
from snodo.config_scalar_edit import ConfigScalarEditError, apply_config_scalar_edits
from snodo.config_validation import validate_config_text


CONFIG_READ_ERROR = "Config file could not be read."
CONFIG_ETAG_MISMATCH = "Config file changed on disk."
CONFIG_EDIT_ERROR = "Config edit is invalid."
CONFIG_WRITE_ERROR = "Config file could not be saved."
CONFIG_BACKUP_ERROR = "Config file could not be backed up."
CONFIG_SAVE_ERROR = CONFIG_WRITE_ERROR

#: Keep this many newest timestamped config backups beside the config file.
BACKUP_RETENTION = 5
#: Fixed label for a backup made before the whole config is replaced.
KEPT_BACKUP_LABEL = "before-pull"
_BACKUP_TIMESTAMP_RE = re.compile(r"\.bak-(\d{8}T\d{6}Z)(?:-(\d+))?\Z")


class ConfigStoreError(Exception):
    """Base exception for config store failures."""


class ConfigReadError(ConfigStoreError):
    """The user config file could not be read or decoded."""


class ConfigEtagMismatch(ConfigStoreError):
    """The supplied etag does not match the config file on disk."""


class ConfigWriteError(ConfigStoreError):
    """The user config file could not be replaced atomically."""


class ConfigEditError(ValueError):
    """A user-config edit is invalid or cannot be verified."""


@dataclass(frozen=True)
class ConfigFile:
    """The current decoded config text and its content hash."""

    path: Path
    text: str
    etag: str

    def __iter__(self):
        return iter((self.path, self.text, self.etag))


def _manager(config_dir: Path | str | None = None) -> ConfigManager:
    if config_dir is None:
        return ConfigManager()
    return ConfigManager(config_dir=Path(config_dir))


def _constant_time_text_equal(left: Any, right: Any) -> bool:
    if not isinstance(left, str) or not isinstance(right, str):
        return False
    try:
        return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
    except UnicodeError:
        return False


def read_config_file(config_dir: Path | str | None = None) -> ConfigFile:
    """Read the user config file together with its sha256 etag."""
    path = _manager(config_dir).config_path
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        data = b""
    except OSError:
        raise ConfigReadError(CONFIG_READ_ERROR) from None
    try:
        text = data.decode("utf-8")
    except UnicodeError:
        raise ConfigReadError(CONFIG_READ_ERROR) from None
    return ConfigFile(path=path, text=text, etag=hashlib.sha256(data).hexdigest())


def _safe_diff(original: str, updated: str) -> str:
    old = original.splitlines(keepends=True)
    new = updated.splitlines(keepends=True)
    for lines in (old, new):
        if lines and not lines[-1].endswith(("\n", "\r")):
            lines[-1] += "\n"
    return "".join(
        difflib.unified_diff(
            old,
            new,
            fromfile="config.yml",
            tofile="config.yml",
            n=0,
        )
    )


def preview_config(
    etag: str,
    edits: list[dict[str, Any]],
    config_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Preview allowlisted scalar edits without writing the config file."""
    current = read_config_file(config_dir)
    if not _constant_time_text_equal(current.etag, etag):
        raise ConfigEtagMismatch(CONFIG_ETAG_MISMATCH)
    try:
        updated, changes = apply_config_scalar_edits(current.text, edits)
    except ConfigScalarEditError as exc:
        raise ConfigEditError(str(exc)) from exc
    except (TypeError, ValueError):
        raise ConfigEditError(CONFIG_EDIT_ERROR) from None
    findings = validate_config_text(updated)
    return {
        "diff": _safe_diff(current.text, updated),
        "changes": changes,
        "valid": not findings,
        "findings": findings,
        "text": updated,
    }


def _read_current_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return b""


def _atomic_write(path: Path, text: str, etag: str) -> None:
    current = _read_current_bytes(path)
    if not _constant_time_text_equal(hashlib.sha256(current).hexdigest(), etag):
        raise ConfigEtagMismatch(CONFIG_ETAG_MISMATCH)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".config.yml.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        current = _read_current_bytes(path)
        if not _constant_time_text_equal(hashlib.sha256(current).hexdigest(), etag):
            raise ConfigEtagMismatch(CONFIG_ETAG_MISMATCH)
        os.replace(temp_path, path)
        os.chmod(path, 0o600)
    finally:
        try:
            if os.path.exists(temp_path):
                os.unlink(temp_path)
        except OSError:
            pass


def write_config(
    etag: str,
    text: str,
    config_dir: Path | str | None = None,
) -> None:
    """Atomically replace the config file after rechecking its etag."""
    path = _manager(config_dir).config_path
    try:
        if not isinstance(text, str):
            raise ConfigWriteError(CONFIG_WRITE_ERROR)
        _atomic_write(path, text, etag)
    except (ConfigEtagMismatch, ConfigWriteError):
        raise
    except OSError:
        raise ConfigWriteError(CONFIG_WRITE_ERROR) from None


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def backup_config(
    config_dir: Path | str | None = None,
    kept: bool = False,
    *,
    keep: bool | None = None,
) -> str | None:
    """Copy an existing config file to a new owner-only timestamped backup.

    Ordinary backups are named like ``config.yml.bak-<UTC time>`` and pruned
    to the newest five. A ``kept`` backup is named like
    ``config.yml.before-pull-<UTC time>`` and is never pruned.
    """
    if keep is not None:
        kept = keep
    path = _manager(config_dir).config_path
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        raise ConfigReadError(CONFIG_READ_ERROR) from None
    label = KEPT_BACKUP_LABEL if kept else "bak"
    base = f"{path.name}.{label}-{_utc_timestamp()}"
    name = base
    suffix = 1
    while True:
        target = path.parent / name
        try:
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            name = f"{base}-{suffix}"
            suffix += 1
            continue
        except OSError:
            raise ConfigWriteError(CONFIG_BACKUP_ERROR) from None
        try:
            with os.fdopen(fd, "wb") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        except OSError:
            try:
                os.unlink(target)
            except OSError:
                pass
            raise ConfigWriteError(CONFIG_BACKUP_ERROR) from None
        if not kept:
            _prune_backups(path)
        return name


def _prune_backups(path: Path) -> None:
    """Keep only the newest bounded set of timestamped config backups."""
    pattern = re.compile(
        rf"^{re.escape(path.name)}\.bak-\d{{8}}T\d{{6}}Z(?:-\d+)?\Z"
    )
    try:
        entries = list(path.parent.iterdir())
    except OSError:
        return
    backups: list[Path] = []
    for entry in entries:
        if not pattern.fullmatch(entry.name):
            continue
        try:
            if entry.is_symlink() or not entry.is_file():
                continue
        except OSError:
            continue
        backups.append(entry)

    def sort_key(entry: Path) -> tuple[str, int]:
        match = _BACKUP_TIMESTAMP_RE.search(entry.name)
        if match is None:
            return ("", 0)
        return (match.group(1), int(match.group(2) or 0))

    backups.sort(key=sort_key, reverse=True)
    for entry in backups[BACKUP_RETENTION:]:
        try:
            os.unlink(entry)
        except OSError:
            continue
