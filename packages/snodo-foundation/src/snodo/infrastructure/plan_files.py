"""Shared, read-only helpers for reading files beneath a plan's project root."""

from __future__ import annotations

import heapq
import json
import re
from pathlib import Path

import yaml

MAX_LOG_BYTES = 200 * 1024
MAX_JOBS = 5000
_SECRET = re.compile(
    r"(?i)\b(?:sndo_|sk-|ghp_)[a-z0-9_\-]+|\bAKIA[A-Z0-9]{16}\b"
    r"|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
    r"|(?<=Bearer )[A-Za-z0-9._~+/=-]+"
    r"|(?<=bearer )[A-Za-z0-9._~+/=-]+"
    r"|(?i:(?:token|api_key|api-key|password|secret|authorization))\s*[=:]\s*[\"']?[^\s\"',}]+"
    r"|https?://[^\s/@:]+:[^\s/@]+@[^\s/]+"
    r"|-----BEGIN [^-]*PRIVATE KEY-----[\s\S]*?(?:-----END [^-]*PRIVATE KEY-----|\Z)"
)


def _read_file(directory: Path, name: str, loader):
    try:
        path = (directory / name).resolve(strict=True)
        if not path.is_relative_to(directory) or not path.is_file():
            return {}
        data = loader(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, UnicodeError, ValueError, yaml.YAMLError, RuntimeError):
        return {}


def _plan_dir(project: Path, name: str) -> Path | None:
    for folder in ("plans", "plans-archive"):
        root = project / ".snodo" / folder
        try:
            # Do not allow the plans root or an individual plan to escape the project.
            resolved_root = root.resolve(strict=True)
            if not resolved_root.is_relative_to((project / ".snodo").resolve()):
                continue
            plan = (root / name).resolve(strict=True)
            if plan.is_relative_to(resolved_root) and plan.is_dir():
                return plan
        except (OSError, RuntimeError):
            continue
    return None


def _redact(value):
    if isinstance(value, str):
        return _SECRET.sub('[redacted]', value)
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, dict):
        return {key: _redact(item) for key, item in value.items()}
    return value


def _inside(path, root):
    try:
        resolved = path.resolve(strict=True)
        return resolved if resolved.is_relative_to(root) else None
    except (OSError, RuntimeError):
        return None


def _jobs(root):
    jobs = _inside(root / 'jobs', root)
    if jobs is None or not jobs.is_dir():
        return []
    def entries():
        try:
            for path in jobs.iterdir():
                resolved = _inside(path, jobs)
                if resolved is not None and resolved.is_dir():
                    try:
                        yield (path.stat().st_mtime_ns, path.name, resolved)
                    except OSError:
                        continue
        except OSError:
            return
    return [entry[2] for entry in heapq.nlargest(MAX_JOBS, entries())]


def _metadata(job, root):
    path = _inside(job / 'task.json', root)
    try:
        if path is None or not path.is_file():
            return {}
        with path.open('rb') as file:
            value = json.loads(file.read(128 * 1024))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, UnicodeError):
        return {}


def _tail(job, root):
    path = _inside(job / 'stdout.log', root)
    try:
        if path is None or not path.is_file():
            return None
        with path.open('rb') as file:
            file.seek(0, 2)
            size = file.tell()
            file.seek(max(0, size - MAX_LOG_BYTES))
            text = file.read(MAX_LOG_BYTES).decode('utf-8', errors='replace')
        return {'source': str(path.relative_to(root)), 'text': text, 'truncated': size > MAX_LOG_BYTES}
    except OSError:
        return None
