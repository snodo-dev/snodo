"""Build the small, read-only fast report of what runs right now.

The ordinary liveness snapshot walks every job, task, plan and recon folder.
This module answers the same "what runs now" question for the fast report by
reading only folders that can still be running.  One builder lives as long as
the reports do: once a job or recon folder is seen finished, it is skipped on
later builds, while newly created folders are noticed by listing the two
directories each time.  Nothing is sent, no thread is started and no setting
is read.
"""

from __future__ import annotations

import builtins
import json
import logging
import math
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from snodo.infrastructure.liveness_calls import collect_calls
from snodo.infrastructure.liveness_reviews import (
    REVIEW_MIN_INTERFACE,
    collect_fast_reviews,
)
from snodo.infrastructure.recon_progress import read_recon_progress

_logger = logging.getLogger(__name__)

REPORT_KIND = "now"
MAX_REPORT_BYTES = 16_000
REVIEWS_MIN_INTERFACE = REVIEW_MIN_INTERFACE

#: Recon event kinds that mean an agent has answered or failed.  Every other
#: kind (start, tool_turn, failover, or a future kind) is still in progress.
_TERMINAL_AGENT_EVENTS = frozenset({"finish", "failure"})

#: Same inactivity window the ordinary liveness snapshot uses for a recon
#: record that carries no owning pid.
_RECON_STALE_AFTER_SECONDS = 600.0

#: Job statuses that are not running yet and may become running later, so they
#: must not be remembered as finished.
_JOB_WAITING_STATUSES = frozenset({"queued", "pending"})

# Captured so a test's monkeypatch of Path.read_text or builtins.open is seen
# by the read helper (the read itself never changes).
_REAL_PATH_READ_TEXT = Path.read_text
_REAL_BUILTINS_OPEN = builtins.open


def _read_text(path: Path) -> str:
    if Path.read_text is not _REAL_PATH_READ_TEXT:
        return path.read_text(encoding="utf-8")
    if builtins.open is not _REAL_BUILTINS_OPEN:
        with builtins.open(path, "r", encoding="utf-8") as stream:
            return stream.read()
    return path.read_text(encoding="utf-8")


def _read_json(path: Path) -> dict | None:
    """Read one JSON object; an unreadable or corrupt file reads as None."""
    try:
        data = json.loads(_read_text(path))
    except (
        FileNotFoundError,
        json.JSONDecodeError,
        OSError,
        UnicodeDecodeError,
        RecursionError,
    ) as exc:
        _logger.debug("now report: %s unreadable: %s", path, exc)
        return None
    return data if isinstance(data, dict) else None


def _resolve_now(value: Any) -> tuple[float, str]:
    """Return epoch seconds and the ISO snapshot time for *value*."""
    if value is None:
        current = time.time()
        return current, datetime.fromtimestamp(current, UTC).isoformat()
    if isinstance(value, datetime):
        moment = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        try:
            return moment.timestamp(), moment.astimezone(UTC).isoformat()
        except (OverflowError, OSError, ValueError):
            pass
    elif not isinstance(value, bool) and isinstance(value, (int, float)):
        current = float(value)
        if math.isfinite(current):
            try:
                return current, datetime.fromtimestamp(current, UTC).isoformat()
            except (OverflowError, OSError, ValueError):
                pass
    current = time.time()
    return current, datetime.fromtimestamp(current, UTC).isoformat()


def _as_iso(value: Any) -> Any:
    """Epoch numbers become ISO strings; anything else passes through."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(value, UTC).isoformat()
        except (OverflowError, OSError, ValueError):
            return value
    return value


def _mtime_or_none(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _pid_alive(pid: Any) -> bool | None:
    if pid is None:
        return None
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (ValueError, OSError):
        return None
    return True


def _job_entries(jobs_dir: Path) -> list[Path]:
    if not jobs_dir.is_dir():
        return []
    try:
        return [
            entry
            for entry in sorted(jobs_dir.iterdir())
            if entry.is_dir() and entry.name.startswith("j_")
        ]
    except OSError:
        return []


def _running_job_rows(
    root: Path,
    finished: set[str],
) -> list[dict]:
    """Read only jobs not already seen finished; return the running ones."""
    rows: list[dict] = []
    for entry in _job_entries(root / ".snodo" / "jobs"):
        name = entry.name
        if name in finished:
            continue
        state = _read_json(entry / "state.json")
        if state is None:
            continue
        status = state.get("status")
        if not isinstance(status, str) or not status:
            continue
        if status == "running":
            rows.append({
                "id": name,
                "status": "running",
                "started_at": _as_iso(state.get("started_at")),
            })
            continue
        if status not in _JOB_WAITING_STATUSES:
            finished.add(name)
    return rows


def _recon_entries(recons_dir: Path) -> list[Path]:
    if not recons_dir.is_dir():
        return []
    try:
        return [
            entry for entry in sorted(recons_dir.iterdir()) if entry.is_dir()
        ]
    except OSError:
        return []


def _running_agent_rows(entry: Path) -> list[dict]:
    try:
        progress = read_recon_progress(entry)
    except Exception as exc:  # noqa: BLE001 — one unreadable recon is skipped
        _logger.debug("now report: recon progress %s unreadable: %s", entry, exc)
        return []
    agents: list[dict] = []
    for agent in progress:
        if not isinstance(agent, dict):
            continue
        if agent.get("last_event") in _TERMINAL_AGENT_EVENTS:
            continue
        agents.append({
            "lane": agent.get("lane"),
            "model": agent.get("model"),
        })
    return agents


def _running_recons(
    root: Path,
    current: float,
    finished: set[str],
) -> list[dict]:
    """Read only recons not already seen finished; return the running ones."""
    recons: list[dict] = []
    for entry in _recon_entries(root / ".snodo" / "recons"):
        name = entry.name
        if name in finished:
            continue
        state = _read_json(entry / "state.json")
        if state is None:
            continue
        status = state.get("status")
        if not isinstance(status, str) or not status:
            continue
        if status != "running":
            if status not in _JOB_WAITING_STATUSES:
                finished.add(name)
            continue
        pid = state.get("pid")
        pid = pid if isinstance(pid, int) and not isinstance(pid, bool) else None
        if pid is not None and _pid_alive(pid) is False:
            continue
        activity = _mtime_or_none(entry / "state.json")
        if pid is None and (
            activity is None or current - activity >= _RECON_STALE_AFTER_SECONDS
        ):
            continue
        recons.append({
            "id": str(state.get("recon_id") or name),
            "started_at": _as_iso(state.get("created_at")),
            "agents": _running_agent_rows(entry),
        })
    return recons


def _reviews_visible(interface_version: Any) -> bool:
    return (
        isinstance(interface_version, int)
        and not isinstance(interface_version, bool)
        and interface_version >= REVIEWS_MIN_INTERFACE
    )


def _current_interface_version(session_id: str) -> Any:
    """The cached lease's interface version, or None when no lease is known."""
    try:
        from snodo.infrastructure import cloud_lease
        lease = cloud_lease.get_current_lease(session_id)
    except Exception:  # noqa: BLE001 — a missing lease never breaks a report
        return None
    return getattr(lease, "interface_version", None)


def _started_epoch(value: Any) -> float:
    if not isinstance(value, str) or not value:
        return float("-inf")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.timestamp()
    except (OverflowError, OSError, ValueError):
        return float("-inf")


def _json_size(report: dict) -> int:
    return len(json.dumps(report).encode("utf-8"))


def _fit_report(report: dict) -> dict:
    """Drop oldest calls until the JSON body fits; then oldest recons."""
    if _json_size(report) <= MAX_REPORT_BYTES:
        return report
    calls = report["calls"]
    while calls and _json_size(report) > MAX_REPORT_BYTES:
        oldest = min(
            range(len(calls)),
            key=lambda index: _started_epoch(calls[index].get("started_at")),
        )
        calls.pop(oldest)
    recons = report["recons"]
    while recons and _json_size(report) > MAX_REPORT_BYTES:
        oldest = min(
            range(len(recons)),
            key=lambda index: _started_epoch(recons[index].get("started_at")),
        )
        recons.pop(oldest)
    return report


class NowReportBuilder:
    """Stateful, read-only builder of the fast report for one project."""

    def __init__(
        self,
        *args: str | Path,
        session_id: str | None = None,
        project_root: str | Path | None = None,
        interface_version: int | None = None,
    ):
        if len(args) == 2:
            session_id, project_root = args
        elif len(args) == 1:
            if project_root is None and session_id is not None:
                project_root = args[0]
            elif project_root is None:
                project_root = args[0]
            else:
                raise TypeError("unexpected positional arguments")
        elif len(args) > 2:
            raise TypeError("too many positional arguments")
        self._default_session = session_id
        self._default_root = project_root
        self._default_interface_version = interface_version
        self._finished_jobs: dict[str, set[str]] = {}
        self._finished_recons: dict[str, set[str]] = {}

    def build(
        self,
        session_id: str | None = None,
        project_root: str | Path | None = None,
        *,
        now: float | datetime | None = None,
        interface_version: int | None = None,
    ) -> dict[str, Any]:
        """Build the current report, skipping folders already seen finished."""
        session = session_id if session_id is not None else self._default_session
        if session is None:
            raise ValueError("session_id is required")
        root_arg = project_root if project_root is not None else self._default_root
        if root_arg is None:
            raise ValueError("project_root is required")
        root = Path(root_arg)
        try:
            key = str(root.resolve())
        except OSError:
            key = str(root)
        finished_jobs = self._finished_jobs.setdefault(key, set())
        finished_recons = self._finished_recons.setdefault(key, set())
        current, snapshot_at = _resolve_now(now)

        rows = _running_job_rows(root, finished_jobs)
        try:
            calls = collect_calls(root, rows, now=current)
        except Exception as exc:  # noqa: BLE001 — an unreadable job is skipped
            _logger.debug("now report: calls unreadable: %s", exc)
            calls = []
        recons = _running_recons(root, current, finished_recons)
        version = (
            interface_version if interface_version is not None
            else self._default_interface_version
        )
        if version is None:
            version = _current_interface_version(session)
        if _reviews_visible(version):
            recons.extend(collect_fast_reviews(root))
        report = {
            "report": REPORT_KIND,
            "session_id": session,
            "snapshot_at": snapshot_at,
            "calls": calls,
            "recons": recons,
        }
        return _fit_report(report)

    def report(
        self,
        session_id: str | None = None,
        project_root: str | Path | None = None,
        *,
        now: float | datetime | None = None,
        interface_version: int | None = None,
    ) -> dict[str, Any]:
        """Alias of :meth:`build`."""
        return self.build(
            session_id, project_root, now=now,
            interface_version=interface_version,
        )

    def __call__(
        self,
        session_id: str | None = None,
        project_root: str | Path | None = None,
        *,
        now: float | datetime | None = None,
        interface_version: int | None = None,
    ) -> dict[str, Any]:
        return self.build(
            session_id, project_root, now=now,
            interface_version=interface_version,
        )


_DEFAULT_BUILDER = NowReportBuilder()


def build_now_report(
    session_id: str,
    project_root: str | Path,
    *,
    builder: NowReportBuilder | None = None,
    now: float | datetime | None = None,
    interface_version: int | None = None,
) -> dict[str, Any]:
    """Build one fast report, optionally reusing a caller's builder."""
    return (builder or _DEFAULT_BUILDER).build(
        session_id, project_root, now=now,
        interface_version=interface_version,
    )


NowReport = NowReportBuilder
NowReportReader = NowReportBuilder
LivenessNowReport = NowReportBuilder
