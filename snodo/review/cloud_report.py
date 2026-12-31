"""Report a running review to snodo cloud like a recon (ADR 084).

FILE: snodo/review/cloud_report.py

A review is sent only when cloud sync is enabled, the repository has a project
id, and the cloud lease advertises interface 16 or later.  Under that gate the
module writes the two existing recon events for the review, asks the liveness
path to report the running review while it works, posts one last live report
without the review, and lets the normal audit sync send the events.  When any
gate is missing nothing is written to the project and nothing is sent.

Every network wait shares one small budget (under two seconds in all), so a
cloud that does not answer can never slow the review, change its output or
change its exit code.  Findings, file names, the pull-request title, the diff
and error texts are never placed in an event, snapshot or usage row.
"""

from __future__ import annotations

import logging
import math
import os
import threading
import time
from pathlib import Path
from typing import Any, Mapping

_logger = logging.getLogger(__name__)

REVIEW_KIND = "review"
MIN_INTERFACE_VERSION = 16
CLOUD_WAIT_BUDGET_SECONDS = 1.5


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _first(value: Any, *names: str) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if value.get(name) is not None:
                return value.get(name)
        return None
    for name in names:
        candidate = getattr(value, name, None)
        if candidate is not None:
            return candidate
    return None


def _as_int(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0


def _as_seconds(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _as_cost(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _answer_model(answer: Any) -> str:
    value = _first(answer, "model", "name")
    if value is None:
        return ""
    return str(value).strip()


def _add_cost(first: float | None, second: float | None) -> float | None:
    if first is None:
        return second
    if second is None:
        return first
    return first + second


def _comparison_usage(agreement: Any) -> dict[str, dict[str, Any]]:
    if agreement is None:
        return {}
    entries = _first(agreement, "model_usage", "comparison_usage", "usage_by_model")
    if entries is None:
        return {}
    if isinstance(entries, Mapping):
        items = [
            {"model": model, **dict(value)}
            if isinstance(value, Mapping)
            else {"model": model}
            for model, value in entries.items()
        ]
    else:
        try:
            items = list(entries)
        except TypeError:
            return {}
    totals: dict[str, dict[str, Any]] = {}
    for entry in items:
        model = _answer_model(entry)
        if not model:
            continue
        entry_input = _as_int(_first(entry, "input_tokens", "prompt_tokens"))
        entry_output = _as_int(_first(entry, "output_tokens", "completion_tokens"))
        entry_cost = _as_cost(_first(entry, "cost_usd", "cost"))
        current = totals.get(model)
        if current is None:
            totals[model] = {
                "input_tokens": entry_input,
                "output_tokens": entry_output,
                "cost_usd": entry_cost,
            }
        else:
            current["input_tokens"] += entry_input
            current["output_tokens"] += entry_output
            current["cost_usd"] = _add_cost(current["cost_usd"], entry_cost)
    return totals


def _answer_answered(answer: Any) -> bool:
    if isinstance(answer, Mapping):
        for name in ("answered", "ok", "succeeded"):
            if name in answer:
                return bool(answer[name])
        return False
    for name in ("ok", "answered", "succeeded"):
        if hasattr(answer, name):
            return bool(getattr(answer, name))
    return False


def _answers(result: Any) -> list[Any]:
    if result is None:
        return []
    if isinstance(result, Mapping):
        answers = result.get("answers")
    else:
        answers = getattr(result, "answers", None)
    if answers is None:
        return []
    try:
        return list(answers)
    except TypeError:
        return []


def _short_commit(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    clean = "".join(ch for ch in value if ch.isprintable()).strip()
    return clean[:7]


def _pull_request(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit() and int(text) > 0:
            return int(text)
    return None


def _change_number(change: Any) -> int | None:
    if change is None:
        return None
    for name in ("number", "pull_request", "change_number", "pr_number", "pr"):
        number = _pull_request(_field(change, name))
        if number is not None:
            return number
    return None


def _change_commit(change: Any, *names: str) -> str:
    if change is None:
        return ""
    for name in names:
        value = _field(change, name)
        short = _short_commit(value)
        if short:
            return short
    return ""


def _lease_version(lease: Any) -> int:
    version = getattr(lease, "interface_version", None)
    if isinstance(version, bool) or not isinstance(version, int):
        return 0
    return version


def _usage_row(
    model: str,
    *,
    input_tokens: int,
    output_tokens: int,
    cost_usd: float | None,
    duration_ms: float | None,
    outcome: str,
) -> dict[str, Any]:
    return {
        "role": "recon",
        "task_ref": None,
        "attempt": None,
        "agent": model,
        "model": model,
        "served_model": None,
        "provider": None,
        "calls": 1,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_tokens": None,
        "cache_write_tokens": None,
        "cost_usd": cost_usd,
        "duration_ms": duration_ms,
        "outcome": outcome,
        "error_class": None,
    }


class CloudReviewReport:
    """Send one review's metadata and progress, bounded and best effort."""

    def __init__(
        self,
        project_root: Any,
        *,
        change: Any = None,
        models: list[str] | tuple[str, ...] = (),
        config: Mapping[str, Any] | None = None,
        budget: float = CLOUD_WAIT_BUDGET_SECONDS,
    ) -> None:
        self._root = Path(project_root)
        self._change = change
        self._models = list(dict.fromkeys(str(model) for model in models if str(model)))
        self._config = config
        self._budget = max(0.0, float(budget))
        self._spent = 0.0
        self._lock = threading.RLock()
        self._started = False
        self._finished = False
        self._installed = False
        self._review_id = ""
        self._project_id = ""
        self._event_session_id = ""
        self._liveness_session_id = ""
        self._config_used: Mapping[str, Any] | None = None
        self._audit_log: Any = None
        self._created_at = 0.0
        self._stop = threading.Event()
        self._first_report = threading.Event()
        self._live_thread: threading.Thread | None = None

    def _remaining(self) -> float:
        return max(0.0, self._budget - self._spent)

    def _consume(self, seconds: float) -> None:
        if seconds > 0:
            self._spent += float(seconds)

    def _bounded_call(self, function: Any) -> Any:
        timeout = self._remaining()
        if timeout <= 0:
            return None
        holder: dict[str, Any] = {}

        def target() -> None:
            try:
                holder["value"] = function()
            except BaseException as exc:  # noqa: BLE001 - a cloud failure never reaches the review
                holder["error"] = exc

        thread = threading.Thread(target=target, daemon=True)
        started = time.monotonic()
        thread.start()
        thread.join(timeout)
        self._consume(time.monotonic() - started)
        if thread.is_alive():
            return None
        if "error" in holder:
            _logger.debug("review cloud gate failed: %s", type(holder["error"]).__name__)
            return None
        return holder.get("value")

    def _config_value(self) -> Mapping[str, Any]:
        if self._config is not None:
            return self._config
        from snodo.config import ConfigManager

        loaded = ConfigManager().load()
        return loaded if isinstance(loaded, Mapping) else {}

    def _start_event(self) -> dict[str, Any]:
        event: dict[str, Any] = {
            "recon_id": self._review_id,
            "query": "",
            "paths": [],
            "agent_count": len(self._models),
            "agent_models": [[model] for model in self._models],
            "session_id": self._event_session_id,
            "created_at": self._created_at,
            "kind": REVIEW_KIND,
            "origin": "ci" if "CI" in os.environ else "local",
        }
        pull_request = _change_number(self._change)
        if pull_request is not None:
            event["pull_request"] = pull_request
        else:
            base = _change_commit(self._change, "base_commit", "base", "base_sha")
            head = _change_commit(self._change, "head_commit", "head", "head_sha")
            if base:
                event["base"] = base
            if head:
                event["head"] = head
        return event

    def _usage_rows(self, result: Any, agreement: Any = None) -> list[dict[str, Any]]:
        by_model: dict[str, Any] = {}
        for answer in _answers(result):
            name = _answer_model(answer)
            if name:
                by_model[name] = answer
        comparison = _comparison_usage(agreement)
        rows: list[dict[str, Any]] = []
        for model in self._models:
            answer = by_model.get(model)
            extra = comparison.get(model)
            if answer is None:
                rows.append(_usage_row(
                    model,
                    input_tokens=extra["input_tokens"] if extra else 0,
                    output_tokens=extra["output_tokens"] if extra else 0,
                    cost_usd=extra["cost_usd"] if extra else None,
                    duration_ms=None,
                    outcome="failed",
                ))
                continue
            seconds = _as_seconds(_first(answer, "seconds", "elapsed", "duration"))
            duration_ms = round(seconds * 1000.0, 3) if seconds is not None else None
            input_tokens = _as_int(_first(answer, "input_tokens", "prompt_tokens"))
            output_tokens = _as_int(_first(answer, "output_tokens", "completion_tokens"))
            cost_usd = _as_cost(_first(answer, "cost_usd", "cost"))
            if extra:
                input_tokens += extra["input_tokens"]
                output_tokens += extra["output_tokens"]
                cost_usd = _add_cost(cost_usd, extra["cost_usd"])
            rows.append(_usage_row(
                model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=cost_usd,
                duration_ms=duration_ms,
                outcome="succeeded" if _answer_answered(answer) else "failed",
            ))
        return rows

    def _completed_event(
        self,
        completed_at: float,
        result: Any,
        findings: int,
        failed: bool,
        agreement: Any = None,
    ) -> dict[str, Any]:
        rows = self._usage_rows(result, agreement)
        succeeded = sum(1 for row in rows if row["outcome"] == "succeeded")
        failed_agents = max(0, len(rows) - succeeded)
        stopped = bool(failed) or succeeded == 0
        return {
            "recon_id": self._review_id,
            "status": "failed" if stopped else "complete",
            "succeeded_agents": succeeded,
            "failed_agents": failed_agents,
            "duration": max(0.0, completed_at - self._created_at),
            "completed_at": completed_at,
            "summary": "",
            "usage": rows,
            "kind": REVIEW_KIND,
            "finding_count": _as_int(findings),
        }


    def _allow_sequence_zero(self, audit_log: Any) -> None:
        """Let a first review event at sequence 0 be sent by the cursor sync.

        The audit chain numbers its first event 0, while an unset cursor is
        also 0 and selects events after it.  On a brand new project chain the
        review's own start event would otherwise be skipped; a -1 cursor
        starts before the first event and advances normally after delivery.
        """
        try:
            if getattr(audit_log, "events", None):
                return
            archives = getattr(audit_log, "_archive_paths", lambda: [])()
            if archives:
                return
            from snodo.infrastructure.cloud_sync import CloudSyncState

            state = CloudSyncState()
            project_key = CloudSyncState.project_cursor_id(self._project_id)
            session_key = self._event_session_id or project_key
            keys = {project_key, session_key}
            data = state._load()
            needs = any(
                not isinstance(data.get(key), dict)
                or data.get(key, {}).get("last_synced_sequence", 0) == 0
                for key in keys
            )
            if not needs:
                return

            def update(payload: dict[str, Any]) -> None:
                for key in keys:
                    entry = payload.get(key)
                    if not isinstance(entry, dict):
                        payload[key] = {"last_synced_sequence": -1}
                    elif entry.get("last_synced_sequence", 0) == 0:
                        entry["last_synced_sequence"] = -1

            state._update(update)
        except Exception:  # noqa: BLE001, S110 - cursor help never breaks the review
            pass

    def start(self, review_id: str) -> None:
        """Write the starting review event when all cloud gates are met."""
        if not review_id or self._started or self._finished:
            return
        installed_here = False
        try:
            from snodo.config import get_cloud_lease_url
            from snodo.infrastructure import cloud_liveness, cloud_lease
            from snodo.infrastructure.cloud_credentials import safe_cloud_sync_credential
            from snodo.infrastructure.cloud_sync import CloudSyncState, _should_sync
            from snodo.infrastructure.liveness_recons import project_identity

            if os.environ.get("SNODO_BENCHMARK") == "1":
                return
            config = self._config_value()
            if not _should_sync(config):
                return
            project_id, _scope = project_identity(str(self._root))
            if not project_id:
                return
            event_session = cloud_liveness._active_session_id(str(self._root))
            liveness_session = event_session or CloudSyncState.project_cursor_id(project_id)
            credential, oauth = safe_cloud_sync_credential(config)
            if not credential:
                return
            lease_url = get_cloud_lease_url(config)
            state = CloudSyncState()

            def acquire() -> Any:
                return cloud_lease.get_admission_lease(
                    credential, lease_url, session_id=liveness_session,
                    sync_state=state, oauth=oauth, config=config,
                )

            lease = self._bounded_call(acquire)
            if _lease_version(lease) < MIN_INTERFACE_VERSION:
                return

            from snodo.infrastructure.audit import AuditLog

            audit_log = AuditLog(
                str(self._root / ".snodo" / "audit.log"), project_id=project_id,
            )
            self._review_id = str(review_id)
            self._project_id = project_id
            self._event_session_id = event_session
            self._liveness_session_id = liveness_session
            self._config_used = config
            self._audit_log = audit_log
            self._created_at = time.time()
            self._allow_sequence_zero(audit_log)
            audit_log.append_event("recon_started", self._start_event())
            cloud_liveness.install()
            installed_here = True
            self._started = True
            self._installed = installed_here
            installed_here = False
            self._stop.clear()
            self._first_report.clear()
            self._live_thread = threading.Thread(
                target=self._live_loop, daemon=True,
            )
            self._live_thread.start()
            timeout = self._remaining()
            if timeout > 0:
                started = time.monotonic()
                self._first_report.wait(timeout)
                self._consume(time.monotonic() - started)
        except Exception as exc:  # noqa: BLE001 - reporting never disturbs a review
            if installed_here:
                try:
                    from snodo.infrastructure import cloud_liveness

                    cloud_liveness.uninstall()
                except Exception:  # noqa: BLE001, S110
                    pass
            _logger.debug("review cloud start skipped: %s", type(exc).__name__)

    def _live_loop(self) -> None:
        """Send live reports while the review runs, stopping at the end."""
        from snodo.infrastructure import cloud_liveness

        first = True
        root = str(self._root)
        try:
            while not self._stop.is_set():
                try:
                    snapshot = cloud_liveness.build_liveness_snapshot(
                        self._liveness_session_id, root,
                    )
                    if snapshot is None:
                        break
                    cloud_liveness._post_snapshot(
                        snapshot, config=self._config_used, project_root=root,
                    )
                except Exception as exc:  # noqa: BLE001 - a report never disturbs the review
                    _logger.debug("review live report skipped: %s", type(exc).__name__)
                finally:
                    if first:
                        self._first_report.set()
                        first = False
                if self._stop.is_set():
                    break
                try:
                    interval = cloud_liveness._interval_seconds(
                        self._config_used, self._liveness_session_id,
                    )
                except Exception:  # noqa: BLE001
                    interval = 60.0
                self._stop.wait(max(0.05, float(interval)))
        finally:
            if first:
                self._first_report.set()

    def _post_final_snapshot(self) -> None:
        try:
            from snodo.infrastructure import cloud_liveness
            from snodo.infrastructure.liveness_join import snapshot_body
            from snodo.infrastructure.liveness_recons import snapshot_identity

            root = str(self._root)
            snapshot = cloud_liveness.build_liveness_snapshot(
                self._liveness_session_id, root,
            )
            if isinstance(snapshot, dict) and isinstance(snapshot.get("recons"), list):
                kept = [
                    entry for entry in snapshot["recons"]
                    if not (
                        isinstance(entry, dict)
                        and str(entry.get("id") or "") == self._review_id
                    )
                ]
                if len(kept) != len(snapshot["recons"]):
                    snapshot = {**snapshot, "recons": kept}
            if snapshot is None:
                project_id, scope = snapshot_identity(
                    self._liveness_session_id, None, root,
                )
                if not project_id:
                    from snodo.project import scope_for_project_id

                    project_id = self._project_id
                    scope = scope_for_project_id(project_id)
                audit_path = self._root / ".snodo" / "audit.log"
                last_event = cloud_liveness._last_audit_event(audit_path)
                snapshot = snapshot_body(
                    session_id=self._liveness_session_id,
                    project_id=project_id,
                    scope=scope,
                    display_name=self._root.name,
                    run_started_at=None,
                    plans=[],
                    tasks=[],
                    jobs=[],
                    recons=[],
                    calls=[],
                    task_status_counts={},
                    job_status_counts={},
                    last_event=last_event,
                    last_activity_at=cloud_liveness._last_activity_at(
                        self._root, last_event,
                    ),
                    snapshot_at=cloud_liveness._now_iso(),
                )
            cloud_liveness._post_snapshot(
                snapshot, config=self._config_used, project_root=root,
            )
        except Exception as exc:  # noqa: BLE001 - a report never disturbs the review
            _logger.debug("review final live report skipped: %s", type(exc).__name__)

    def _join_thread(self, thread: Any, deadline: float) -> None:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not thread.is_alive():
            return
        started = time.monotonic()
        try:
            thread.join(timeout=remaining)
        except Exception:  # noqa: BLE001, S110
            pass
        self._consume(time.monotonic() - started)

    def _join_pending_syncs(self, deadline: float) -> None:
        from snodo.infrastructure import cloud_sync

        lock = getattr(cloud_sync, "_pending_syncs_lock", None)
        pending = getattr(cloud_sync, "_pending_syncs", None)
        if lock is None or pending is None:
            return
        for _ in range(4):
            with lock:
                entries = list(pending)
            if not entries:
                return
            for entry in entries:
                thread = entry[0]
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                if not thread.is_alive():
                    continue
                started = time.monotonic()
                try:
                    thread.join(timeout=remaining)
                except Exception:  # noqa: BLE001, S110
                    pass
                self._consume(time.monotonic() - started)
            ids = {id(entry) for entry in entries}
            with lock:
                pending[:] = [entry for entry in pending if id(entry) not in ids]
            if time.monotonic() >= deadline:
                return

    def _detach_pending_syncs(self) -> None:
        from snodo.infrastructure import cloud_sync

        lock = getattr(cloud_sync, "_pending_syncs_lock", None)
        pending = getattr(cloud_sync, "_pending_syncs", None)
        if lock is None or pending is None:
            return
        with lock:
            pending[:] = []

    def _drain(self, final_thread: Any) -> None:
        from snodo.infrastructure import cloud_liveness, cloud_sync

        deadline = time.monotonic() + self._remaining()
        self._join_thread(self._live_thread, deadline)
        self._join_thread(final_thread, deadline)
        remaining = max(0.0, deadline - time.monotonic())
        started = time.monotonic()
        cloud_liveness.wait_for_pushes(timeout=remaining)
        self._consume(time.monotonic() - started)
        self._join_pending_syncs(deadline)
        if time.monotonic() < deadline and self._audit_log is not None:
            started = time.monotonic()
            try:
                cloud_sync.sync_if_enabled(
                    self._event_session_id, str(self._root),
                    self._audit_log, config=self._config_used,
                )
            except Exception:  # noqa: BLE001, S110
                pass
            self._consume(time.monotonic() - started)
            self._join_pending_syncs(deadline)
        self._detach_pending_syncs()

    def finish(
        self,
        *,
        result: Any = None,
        findings: int = 0,
        failed: bool = False,
        agreement: Any = None,
    ) -> None:
        """Write the ending review event and the last live report."""
        with self._lock:
            if not self._started or self._finished:
                return
            self._finished = True
        try:
            from snodo.infrastructure import cloud_liveness

            self._stop.set()
            if self._installed:
                try:
                    cloud_liveness.uninstall()
                except Exception:  # noqa: BLE001, S110
                    pass
                self._installed = False
            completed_at = time.time()
            event = self._completed_event(
                completed_at, result, findings, failed, agreement,
            )
            try:
                self._audit_log.append_event("recon_completed", event)
            except Exception as exc:  # noqa: BLE001 - an audit failure never disturbs the review
                _logger.debug("review cloud completion event skipped: %s", type(exc).__name__)
            deadline = time.monotonic() + self._remaining()
            self._join_thread(self._live_thread, deadline)
            final_thread = threading.Thread(
                target=self._post_final_snapshot, daemon=True,
            )
            final_thread.start()
            self._drain(final_thread)
        except Exception as exc:  # noqa: BLE001 - reporting never disturbs a review
            _logger.debug("review cloud finish skipped: %s", type(exc).__name__)
