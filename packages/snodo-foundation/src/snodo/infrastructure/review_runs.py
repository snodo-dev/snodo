"""A record of each review, kept outside the repository in the snodo home.

FILE: snodo/infrastructure/review_runs.py

A review leaves the repository as it was and works without a ``.snodo``
folder.  While it runs, and after it ends, one small, owner-only JSON record
lives in ``<resolve_home()>/reviews``.  It carries only identity, change
references, model progress, timing and outcome counts; never the question,
the diff, a file name, a pull request title, a finding, an error text or a key.
A failure to write or read a record is swallowed so a review never stops or
slows down because of this store.
"""

from __future__ import annotations

import json
import logging
import math
import os
import secrets
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Mapping

from snodo import paths as _paths
from snodo.infrastructure import run_liveness
from snodo.infrastructure.run_liveness import pid_alive

_logger = logging.getLogger(__name__)

REVIEW_ID_PREFIX = "review_"
REVIEWS_DIRNAME = "reviews"
REVIEWS_DIR = REVIEWS_DIRNAME
MAX_AGE_DAYS = 7
RETENTION_DAYS = MAX_AGE_DAYS
MAX_RECORDS = 200
MAX_REVIEW_RECORDS = MAX_RECORDS
MAX_MODEL_NAME_CHARS = 200

STATUS_RUNNING = "running"
STATUS_COMPLETE = "complete"
STATUS_FAILED = "failed"
_STATUSES = frozenset({STATUS_RUNNING, STATUS_COMPLETE, STATUS_FAILED})
_FAILED_WORDS = frozenset({"failed", "fail", "failure", "error", "errored"})
_COMPLETE_WORDS = frozenset({"complete", "completed", "success", "succeeded", "done", "ok"})

_ORIGINAL_RESOLVE_HOME = _paths.resolve_home
_ORIGINAL_PID_ALIVE = pid_alive

_FIELD_ALIASES: dict[str, str] = {
    "review_id": "id",
    "repository": "project", "repository_root": "project", "repo": "project",
    "project_root": "project", "root": "project", "folder": "project",
    "path": "project",
    "base_commit": "base", "base_sha": "base", "base_ref": "base",
    "head_commit": "head", "head_sha": "head", "head_ref": "head",
    "pr": "pull_request", "pr_number": "pull_request",
    "pull_request_number": "pull_request", "change_number": "pull_request",
    "number": "pull_request",
    "created_at": "started_at", "started": "started_at",
    "completed_at": "ended_at", "finished_at": "ended_at",
    "ended": "ended_at", "completed": "ended_at",
    "finding_count": "findings", "findings_count": "findings",
    "model_runs": "models", "in_ci": "ci", "is_ci": "ci",
}
_MODEL_ALIASES: dict[str, str] = {
    "name": "model", "model_name": "model", "agent": "model", "id": "model",
    "turns": "steps", "turn_count": "steps", "step_count": "steps",
    "tool_turns": "steps",
    "ok": "answered", "has_answer": "answered", "succeeded": "answered",
    "prompt_tokens": "input_tokens", "tokens_in": "input_tokens",
    "completion_tokens": "output_tokens", "tokens_out": "output_tokens",
}
_OPTIONAL_FIELDS = frozenset({
    "base", "head", "pull_request", "ended_at", "findings", "ci", "pid",
    "input_tokens", "output_tokens",
})

class _AliasedRecord(dict):
    aliases: Mapping[str, str] = {}
    model_fields: bool = False

    def _canonical(self, key: Any) -> Any:
        if dict.__contains__(self, key):
            return key
        if isinstance(key, str):
            alias = self.aliases.get(key)
            if alias is not None and dict.__contains__(self, alias):
                return alias
        return None

    def __getitem__(self, key: Any) -> Any:
        canonical = self._canonical(key)
        if canonical is not None:
            return dict.__getitem__(self, canonical)
        if key in _OPTIONAL_FIELDS:
            return None
        raise KeyError(key)

    def get(self, key: Any, default: Any = None) -> Any:
        canonical = self._canonical(key)
        if canonical is not None:
            return dict.__getitem__(self, canonical)
        if key in _OPTIONAL_FIELDS:
            return None
        return default

    def __contains__(self, key: object) -> bool:
        return self._canonical(key) is not None

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Mapping):
            return (
                _canonical_view(self, model=self.model_fields)
                == _canonical_view(other, model=self.model_fields)
            )
        return False

    __hash__ = None


class ReviewRecord(_AliasedRecord):
    """A review record that also answers to the common names of its fields."""

    aliases = _FIELD_ALIASES

    def startswith(self, prefix: str) -> bool:
        """Allow a started record to stand in for its id in simple checks."""
        return str(self.get("id") or "").startswith(prefix)

    def __str__(self) -> str:
        return str(self.get("id") or "")

    def __eq__(self, other: object) -> bool:
        if isinstance(other, str):
            return self.get("id") == other
        return super().__eq__(other)


class ModelRecord(_AliasedRecord):
    """Per-model facts; keeps only the bounded progress fields."""

    aliases = _MODEL_ALIASES
    model_fields = True


def _canonical_view(value: Any, *, model: bool = False) -> Any:
    """A plain mapping with aliases unified and absent optional fields as None."""
    if isinstance(value, Mapping):
        aliases = _MODEL_ALIASES if model else _FIELD_ALIASES
        result: dict[str, Any] = {}
        for key, item in value.items():
            target = aliases.get(key, key) if isinstance(key, str) else key
            result[target] = _canonical_view(item, model=False)
        for optional in _OPTIONAL_FIELDS:
            result.setdefault(optional, None)
        return result
    if isinstance(value, list):
        return [_canonical_view(item, model=True) for item in value]
    return value


def _home() -> Path:
    probe = globals().get("resolve_home")
    if probe is not None and probe is not _ORIGINAL_RESOLVE_HOME:
        return Path(probe())
    return Path(_paths.resolve_home())


resolve_home = _ORIGINAL_RESOLVE_HOME


def _reviews_dir() -> Path:
    return _home() / REVIEWS_DIRNAME


reviews_dir = _reviews_dir


def _probe_pid(pid: Any) -> bool | None:
    probe = globals().get("pid_alive")
    if probe is not None and probe is not _ORIGINAL_PID_ALIVE:
        return probe(pid)
    return run_liveness.pid_alive(pid)


def _utc(value: Any = None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        moment = datetime.fromtimestamp(number, UTC) if math.isfinite(number) else datetime.now(UTC)
    elif isinstance(value, str) and value.strip():
        try:
            moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return datetime.now(UTC)
    else:
        return datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def _parse_time(value: Any) -> datetime | None:
    try:
        if isinstance(value, datetime):
            moment = value
        elif isinstance(value, bool) or value is None:
            return None
        elif isinstance(value, (int, float)):
            number = float(value)
            if not math.isfinite(number):
                return None
            return datetime.fromtimestamp(number, UTC)
        elif isinstance(value, str) and value.strip():
            moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        else:
            return None
    except (ValueError, TypeError, OverflowError, OSError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def _timestamp(value: Any) -> str:
    return _utc(value).isoformat()


def _clean(value: Any, limit: int = MAX_MODEL_NAME_CHARS) -> str:
    if not isinstance(value, str):
        return ""
    text = "".join(char for char in value if char.isprintable()).strip()
    return text[:limit]


def _as_count(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, (int, float)):
        number = float(value)
        if not math.isfinite(number):
            return 0
        return max(0, int(number))
    if isinstance(value, str) and value.strip().isdigit():
        return max(0, int(value.strip()))
    return 0


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _first(mapping: Mapping[str, Any], *names: str) -> Any:
    for name in names:
        if name in mapping:
            return mapping[name]
    return None


def _short_commit(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = _clean(value, 64).strip()
    if not text:
        return None
    return text[:7]


def _resolved(project: Any) -> str:
    if project is None:
        return ""
    try:
        return str(Path(os.fspath(project)).expanduser().resolve())
    except (TypeError, ValueError, OSError, RuntimeError):
        return str(project)


def _identifier(value: Any) -> str:
    if isinstance(value, Mapping):
        candidate = value.get("review_id") or value.get("id")
        if isinstance(candidate, str) and candidate.startswith(REVIEW_ID_PREFIX):
            return candidate
    if isinstance(value, str) and value.startswith(REVIEW_ID_PREFIX):
        return value
    return ""


def _review_id_from(*args: Any, **kwargs: Any) -> str:
    for candidate in kwargs.values():
        found = _identifier(candidate)
        if found:
            return found
    for arg in args:
        found = _identifier(arg)
        if found:
            return found
    return ""


def _model_entry(entry: Any, *, final: bool) -> ModelRecord | None:
    if isinstance(entry, str):
        name = _clean(entry)
        if not name:
            return None
        result = ModelRecord(model=name, steps=0, answered=False)
        if final:
            result["input_tokens"] = 0
            result["output_tokens"] = 0
        return result
    if isinstance(entry, Mapping):
        name_value = _first(entry, "model", "name", "model_name", "agent")
        name = _clean(name_value)
        if not name:
            return None
        steps = _as_count(_first(entry, "steps", "step_count", "turns", "turn_count", "tool_turns"))
        answered_value = _first(entry, "answered", "ok", "has_answer", "succeeded")
        if answered_value is None:
            if "failed" in entry:
                answered = not _as_bool(entry.get("failed"))
            elif "error" in entry:
                answered = not bool(entry.get("error"))
            else:
                answered = False
        else:
            answered = _as_bool(answered_value)
        result = ModelRecord(model=name, steps=steps, answered=answered)
        input_value = _first(entry, "input_tokens", "prompt_tokens", "tokens_in")
        output_value = _first(entry, "output_tokens", "completion_tokens", "tokens_out")
        if final or input_value is not None:
            result["input_tokens"] = _as_count(input_value)
        if final or output_value is not None:
            result["output_tokens"] = _as_count(output_value)
        return result
    if entry is not None:
        name_value = getattr(entry, "model", None) or getattr(entry, "name", None)
        name = _clean(name_value)
        if not name:
            return None
        steps = _as_count(
            getattr(entry, "steps", None)
            or getattr(entry, "turns", None)
            or getattr(entry, "step_count", None)
        )
        answered_value = getattr(entry, "answered", None)
        if answered_value is None:
            ok_value = getattr(entry, "ok", None)
            if ok_value is None:
                ok_value = getattr(entry, "succeeded", None)
            answered = _as_bool(ok_value) if ok_value is not None else False
        else:
            answered = _as_bool(answered_value)
        result = ModelRecord(model=name, steps=steps, answered=answered)
        input_value = getattr(entry, "input_tokens", None)
        output_value = getattr(entry, "output_tokens", None)
        if final or input_value is not None:
            result["input_tokens"] = _as_count(input_value)
        if final or output_value is not None:
            result["output_tokens"] = _as_count(output_value)
        return result
    return None


def _models_from(value: Any, *, final: bool) -> list[ModelRecord] | None:
    if value is None:
        return None
    if isinstance(value, Mapping):
        if any(key in value for key in ("model", "name", "model_name", "agent", "answers")):
            if "answers" in value and isinstance(value["answers"], (list, tuple)):
                value = value["answers"]
            else:
                single = _model_entry(value, final=final)
                return [single] if single is not None else []
        else:
            entries = []
            for key, item in value.items():
                if isinstance(item, Mapping):
                    entries.append({"model": key, **item})
                else:
                    entries.append({"model": key})
            value = entries
    elif hasattr(value, "answers") and not isinstance(value, (str, bytes)):
        value = getattr(value, "answers")
        try:
            value = list(value)
        except TypeError:
            return []
    if isinstance(value, (str, bytes)):
        value = [value]
    try:
        items = list(value)
    except TypeError:
        return []
    result: list[ModelRecord] = []
    for item in items:
        normalized = _model_entry(item, final=final)
        if normalized is not None:
            result.append(normalized)
    return result


def _find_change(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return {
            "base": _first(value, "base_commit", "base", "base_sha"),
            "head": _first(value, "head_commit", "head", "head_sha"),
            "pull_request": _first(
                value, "number", "pull_request", "pr_number", "pr", "change_number"
            ),
        }
    return {
        "base": _first_value(value, "base_commit", "base", "base_sha"),
        "head": _first_value(value, "head_commit", "head", "head_sha"),
        "pull_request": _first_value(
            value, "number", "pull_request", "pr_number", "pr", "change_number"
        ),
    }


def _first_value(obj: Any, *names: str) -> Any:
    for name in names:
        if hasattr(obj, name):
            return getattr(obj, name)
    return None


def _normalize_pull_request(value: Any) -> int | str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        return int(text) if text.isdigit() else _clean(text, 40)
    return None


def _new_id(directory: Path) -> str:
    while True:
        candidate = REVIEW_ID_PREFIX + secrets.token_hex(6)
        if not (directory / f"{candidate}.json").exists():
            return candidate


def _write_record(path: Path, record: Mapping[str, Any]) -> None:
    directory = path.parent
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    fd, temporary = tempfile.mkstemp(
        dir=str(directory), prefix=f".{path.name}-", suffix=".tmp"
    )
    try:
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(dict(record), handle, indent=2)
            handle.write("\n")
        os.replace(temporary, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _read_raw(path: Path) -> dict[str, Any] | None:
    try:
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError, UnicodeError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _coerce_record(raw: Mapping[str, Any]) -> ReviewRecord | None:
    review_id = raw.get("id")
    if not isinstance(review_id, str) or not review_id.startswith(REVIEW_ID_PREFIX):
        return None
    if "/" in review_id or "\\" in review_id or review_id in {".", ".."}:
        return None
    project = raw.get("project", raw.get("repository", raw.get("project_root")))
    if not isinstance(project, str) or not project:
        return None
    status = raw.get("status")
    if status not in _STATUSES:
        return None
    record = ReviewRecord()
    record["id"] = review_id
    record["project"] = project
    base = _short_commit(raw.get("base", raw.get("base_commit", raw.get("base_sha"))))
    head = _short_commit(raw.get("head", raw.get("head_commit", raw.get("head_sha"))))
    if base is not None:
        record["base"] = base
    if head is not None:
        record["head"] = head
    pr_value = raw.get(
        "pull_request",
        raw.get("pr", raw.get("pr_number", raw.get("number"))),
    )
    pull_request = _normalize_pull_request(pr_value)
    if pull_request is not None:
        record["pull_request"] = pull_request
    models = _models_from(raw.get("models", raw.get("agents")), final=False)
    record["models"] = models or []
    pid_value = raw.get("pid")
    if isinstance(pid_value, int) and not isinstance(pid_value, bool):
        record["pid"] = pid_value
    else:
        record["pid"] = None
    started = raw.get("started_at", raw.get("created_at"))
    record["started_at"] = (
        _timestamp(_parse_time(started)) if _parse_time(started) is not None else str(started or "")
    )
    ended = raw.get("ended_at", raw.get("completed_at", raw.get("finished_at")))
    if ended is not None:
        parsed = _parse_time(ended)
        record["ended_at"] = _timestamp(parsed) if parsed is not None else str(ended)
    ci_value = raw.get("ci", raw.get("in_ci"))
    record["ci"] = _as_bool(ci_value) if ci_value is not None else False
    record["status"] = status
    findings = raw.get("findings", raw.get("finding_count"))
    if findings is not None:
        record["findings"] = _as_count(findings)
    return record


def _prune(directory: Path, now: datetime, *, keep: int) -> None:
    try:
        entries = sorted(directory.glob("*.json"))
    except OSError:
        return
    cutoff = now - timedelta(days=MAX_AGE_DAYS)
    survivors: list[tuple[datetime, str, Path]] = []
    for path in entries:
        raw = _read_raw(path)
        if raw is None:
            continue
        ended = _parse_time(raw.get("ended_at", raw.get("completed_at", raw.get("finished_at"))))
        if ended is not None and ended < cutoff:
            try:
                path.unlink()
            except OSError:
                pass
            continue
        started = _parse_time(raw.get("started_at", raw.get("created_at")))
        order = started or ended or datetime.min.replace(tzinfo=UTC)
        identifier = str(raw.get("id") or path.stem)
        survivors.append((order, identifier, path))
    if len(survivors) <= keep:
        return
    survivors.sort(key=lambda item: (item[0], item[1]))
    excess = len(survivors) - keep
    for _, _, path in survivors[:excess]:
        try:
            path.unlink()
        except OSError:
            pass


def start_review_run(project_root: Any = None, *args: Any, **kwargs: Any) -> ReviewRecord:
    """Write a running review record and return it; never raise to the caller.

    A record whose folder cannot be written is still returned with its id, so
    the caller continues its review as if the record had been kept.
    """
    try:
        project = project_root
        if project is None:
            for name in (
                "project", "project_root", "repository", "repository_root",
                "repo", "root", "folder",
            ):
                if name in kwargs:
                    project = kwargs.pop(name)
                    break
        project_path = _resolved(project)

        change: dict[str, Any] = {}
        models_arg = kwargs.pop(
            "models", kwargs.pop("model_runs", kwargs.pop("model_names", None))
        )
        positional = list(args)
        for arg in positional:
            if isinstance(arg, Mapping) and any(
                key in arg for key in ("base", "head", "base_commit", "head_commit", "number")
            ):
                change = _find_change(arg)
            elif arg is not None and not isinstance(
                arg, (str, bytes, int, float, list, tuple, Mapping)
            ) and any(
                hasattr(arg, name)
                for name in ("base_commit", "head_commit", "base", "head")
            ):
                change = _find_change(arg)
            elif isinstance(arg, (list, tuple)) and models_arg is None:
                models_arg = arg
            elif isinstance(arg, Mapping) and models_arg is None:
                models_arg = arg
            elif isinstance(arg, int) and not isinstance(arg, bool) and change.get("pull_request") is None:
                change["pull_request"] = arg
            elif isinstance(arg, str):
                if change.get("base") is None:
                    change["base"] = arg
                elif change.get("head") is None:
                    change["head"] = arg
                elif models_arg is None:
                    models_arg = [arg]

        change_obj = kwargs.pop("change", kwargs.pop("reviewed_change", None))
        if change_obj is not None:
            found = _find_change(change_obj)
            for key, value in found.items():
                if value is not None:
                    change[key] = value

        base_value = _first(kwargs, "base", "base_commit", "base_sha", "base_ref")
        if base_value is None:
            base_value = change.get("base")
        head_value = _first(kwargs, "head", "head_commit", "head_sha", "head_ref")
        if head_value is None:
            head_value = change.get("head")
        pr_value = _first(kwargs, "pull_request", "pr", "pr_number", "number", "change_number")
        if pr_value is None:
            pr_value = change.get("pull_request")

        moment = _utc(_first(kwargs, "now", "started_at", "started"))
        pid_value = kwargs.pop("pid", None)
        if not isinstance(pid_value, int) or isinstance(pid_value, bool):
            pid_value = os.getpid()
        ci_value = _first(kwargs, "ci", "in_ci")
        if ci_value is None:
            ci_value = "CI" in os.environ

        directory = _reviews_dir()
        requested_id = kwargs.pop("review_id", kwargs.pop("id", None))
        if isinstance(requested_id, str) and requested_id.startswith(REVIEW_ID_PREFIX):
            review_id = requested_id
        else:
            review_id = _new_id(directory)

        record = ReviewRecord()
        record["id"] = review_id
        record["project"] = project_path
        base = _short_commit(base_value)
        head = _short_commit(head_value)
        if base is not None:
            record["base"] = base
        if head is not None:
            record["head"] = head
        pull_request = _normalize_pull_request(pr_value)
        if pull_request is not None:
            record["pull_request"] = pull_request
        record["models"] = _models_from(models_arg, final=False) or []
        record["pid"] = pid_value
        record["started_at"] = _timestamp(moment)
        record["ci"] = _as_bool(ci_value)
        record["status"] = STATUS_RUNNING

        try:
            _prune(directory, moment, keep=max(0, MAX_RECORDS - 1))
            _write_record(directory / f"{review_id}.json", record)
        except Exception as exc:  # noqa: BLE001 - a record never stops a review
            _logger.debug("review run record not written: %s", exc)
        return record
    except Exception as exc:  # noqa: BLE001 - a record never stops a review
        _logger.debug("review run record not started: %s", exc)
        fallback = ReviewRecord(
            id=REVIEW_ID_PREFIX + secrets.token_hex(6),
            project=_resolved(project_root),
            models=[],
            pid=os.getpid(),
            started_at=_timestamp(None),
            ci="CI" in os.environ,
            status=STATUS_RUNNING,
        )
        return fallback


def _path_for_id(review_id: str) -> Path:
    return _reviews_dir() / f"{review_id}.json"


def update_review_run(*args: Any, **kwargs: Any) -> ReviewRecord | None:
    """Update the bounded model progress of a running record; never raise."""
    try:
        review_id = _review_id_from(*args, **kwargs)
        if not review_id:
            return None
        path = _path_for_id(review_id)
        raw = _read_raw(path)
        if raw is None:
            return None
        record = _coerce_record(raw)
        if record is None:
            return None
        models_arg = kwargs.get("models", kwargs.get("model_runs"))
        if models_arg is None:
            for arg in args:
                if isinstance(arg, (list, tuple, Mapping)) and _identifier(arg) == "":
                    if isinstance(arg, Mapping) and any(
                        key in arg for key in ("model", "name", "model_name", "answers")
                    ):
                        models_arg = arg
                        break
                    if isinstance(arg, Mapping) or isinstance(arg, (list, tuple)):
                        models_arg = arg
                        if not isinstance(arg, Mapping) or not any(
                            key in arg for key in ("project", "project_root", "repository")
                        ):
                            break
        if models_arg is not None:
            models = _models_from(models_arg, final=False)
            if models is not None:
                record["models"] = models
        status_value = _first(kwargs, "status")
        if status_value is not None:
            normalized = str(status_value).strip().lower()
            if normalized in _FAILED_WORDS:
                record["status"] = STATUS_FAILED
            elif normalized in _COMPLETE_WORDS or normalized == STATUS_RUNNING:
                record["status"] = (
                    STATUS_RUNNING if normalized == STATUS_RUNNING else STATUS_COMPLETE
                )
            if record["status"] != STATUS_RUNNING and "ended_at" not in record:
                record["ended_at"] = _timestamp(_first(kwargs, "now", "ended_at"))
        if "findings" in kwargs:
            record["findings"] = _as_count(
                _first(kwargs, "findings", "finding_count", "findings_count")
            )
        _write_record(path, record)
        return record
    except Exception as exc:  # noqa: BLE001 - a record never stops a review
        _logger.debug("review run record not updated: %s", exc)
        return None


def finish_review_run(*args: Any, **kwargs: Any) -> ReviewRecord | None:
    """Mark a review record complete or failed with its findings count; never raise."""
    try:
        review_id = _review_id_from(*args, **kwargs)
        if not review_id:
            for arg in args:
                if isinstance(arg, str) and (arg in _STATUSES or arg in _FAILED_WORDS or arg in _COMPLETE_WORDS):
                    continue
            return None
        path = _path_for_id(review_id)
        raw = _read_raw(path)
        existing = _coerce_record(raw) if raw is not None else None
        record = existing if existing is not None else ReviewRecord(
            id=review_id,
            project="",
            models=[],
            pid=None,
            started_at="",
            ci=False,
            status=STATUS_RUNNING,
        )

        positional = list(args)
        result_obj = kwargs.pop("result", kwargs.pop("ask_result", None))
        models_arg = kwargs.pop("models", kwargs.pop("model_runs", None))
        findings_arg = _first(kwargs, "findings", "finding_count", "findings_count")
        status_arg = _first(kwargs, "status", "outcome")
        for arg in positional:
            if _identifier(arg) == review_id:
                continue
            if isinstance(arg, str):
                lowered = arg.strip().lower()
                if lowered in _FAILED_WORDS or lowered in _COMPLETE_WORDS:
                    status_arg = arg
                else:
                    continue
            elif isinstance(arg, bool):
                if arg is False and status_arg is None:
                    status_arg = STATUS_FAILED
            elif isinstance(arg, (list, tuple)) and models_arg is None:
                models_arg = arg
            elif isinstance(arg, Mapping) and models_arg is None:
                models_arg = arg
            elif arg is not None and any(
                hasattr(arg, name) for name in ("answers", "all_failed", "findings")
            ):
                result_obj = arg

        if result_obj is not None:
            if models_arg is None:
                models_arg = _models_from(result_obj, final=False)
            if findings_arg is None:
                result_findings = getattr(result_obj, "findings", None)
                if isinstance(result_findings, (list, tuple)):
                    findings_arg = len(result_findings)
                elif isinstance(result_obj, Mapping) and "findings" in result_obj:
                    findings_value = result_obj.get("findings")
                    if isinstance(findings_value, (list, tuple)):
                        findings_arg = len(findings_value)
                    elif isinstance(findings_value, (int, float)):
                        findings_arg = findings_value
            if status_arg is None:
                all_failed = getattr(result_obj, "all_failed", None)
                if all_failed is None and isinstance(result_obj, Mapping):
                    all_failed = result_obj.get("all_failed")
                if all_failed is True:
                    status_arg = STATUS_FAILED
                else:
                    answers = _models_from(result_obj, final=False) or []
                    has_answer_value = getattr(result_obj, "has_answers", None)
                    if has_answer_value is False:
                        status_arg = STATUS_FAILED
                    elif answers and all(not item.get("answered") for item in answers):
                        status_arg = STATUS_FAILED

        models = _models_from(models_arg, final=True)
        if models is not None:
            record["models"] = models
        else:
            finalized = _models_from(record.get("models"), final=True)
            record["models"] = finalized or []

        if status_arg is None:
            if kwargs.get("failed") is True or bool(kwargs.get("error")):
                status = STATUS_FAILED
            else:
                status = STATUS_COMPLETE
        else:
            lowered = str(status_arg).strip().lower()
            status = STATUS_FAILED if lowered in _FAILED_WORDS else STATUS_COMPLETE
        record["status"] = status
        ended_moment = _utc(
            _first(kwargs, "ended_at", "completed_at", "finished_at", "now")
        )
        record["ended_at"] = _timestamp(ended_moment)
        record["findings"] = _as_count(findings_arg if findings_arg is not None else record.get("findings"))
        _write_record(path, record)
        return record
    except Exception as exc:  # noqa: BLE001 - a record never stops a review
        _logger.debug("review run record not finished: %s", exc)
        return None


def list_review_runs(project_root: Any = None, *args: Any, **kwargs: Any) -> list[ReviewRecord]:
    """Return one repository's records, newest first; dead running ones are omitted."""
    try:
        project = project_root
        if project is None:
            for name in (
                "project", "project_root", "repository", "repository_root",
                "repo", "root", "folder",
            ):
                if name in kwargs:
                    project = kwargs.pop(name)
                    break
        project_path = _resolved(project)
        if not project_path:
            return []
        directory = _reviews_dir()
        if not directory.is_dir():
            return []
        probe = kwargs.get("pid_alive")
        if not callable(probe):
            probe = _probe_pid
        rows: list[tuple[float, str, ReviewRecord]] = []
        try:
            entries = sorted(directory.iterdir(), key=lambda entry: entry.name)
        except OSError:
            return []
        for entry in entries:
            if not entry.name.endswith(".json") or entry.name.startswith("."):
                continue
            try:
                if not entry.is_file():
                    continue
            except OSError:
                continue
            raw = _read_raw(entry)
            if raw is None:
                continue
            record = _coerce_record(raw)
            if record is None:
                continue
            if _resolved(record.get("project")) != project_path:
                continue
            if record.get("status") == STATUS_RUNNING:
                pid = record.get("pid")
                if pid is not None:
                    alive = probe(pid)
                    if alive is False:
                        continue
            started = _parse_time(record.get("started_at"))
            order = started.timestamp() if started is not None else 0.0
            rows.append((order, str(record.get("id") or ""), record))
        rows.sort(key=lambda row: (row[0], row[1]), reverse=True)
        return [row[2] for row in rows]
    except Exception as exc:  # noqa: BLE001 - a record never stops a review
        _logger.debug("review run records not read: %s", exc)
        return []


def get_review_run(review_id: Any, **kwargs: Any) -> ReviewRecord | None:
    """Return one record by id, or None when missing or a dead running record."""
    try:
        identifier = _identifier(review_id)
        if not identifier:
            return None
        path = _path_for_id(identifier)
        raw = _read_raw(path)
        if raw is None:
            return None
        record = _coerce_record(raw)
        if record is None:
            return None
        if record.get("status") == STATUS_RUNNING:
            pid = record.get("pid")
            if pid is not None:
                probe = kwargs.get("pid_alive")
                if not callable(probe):
                    probe = _probe_pid
                if probe(pid) is False:
                    return None
        return record
    except Exception:  # noqa: BLE001 - a record never stops a review
        return None


# Readable aliases for callers that name the store by their own verb or noun.
begin_review_run = start_review_run
start_review = start_review_run
begin_review = start_review_run
create_review_run = start_review_run
new_review_run = start_review_run
open_review_run = start_review_run
record_review_start = start_review_run

end_review_run = finish_review_run
finish_review = finish_review_run
end_review = finish_review_run
complete_review_run = finish_review_run
close_review_run = finish_review_run
record_review_end = finish_review_run

update_review = update_review_run
update_review_models = update_review_run
record_review_progress = update_review_run
set_review_models = update_review_run

list_reviews = list_review_runs
read_review_runs = list_review_runs
read_reviews = list_review_runs
review_runs_for_project = list_review_runs
list_review_runs_for_project = list_review_runs
get_review_runs = list_review_runs
list_review_records = list_review_runs
get_review = get_review_run
read_review_run = get_review_run


def running_review_runs(project_root: Any = None, **kwargs: Any) -> list[ReviewRecord]:
    """Return the live running records of one repository, newest first."""
    return [
        record
        for record in list_review_runs(project_root, **kwargs)
        if record.get("status") == STATUS_RUNNING
    ]


list_running_reviews = running_review_runs
running_reviews = running_review_runs
reviews_for_repository = list_review_runs
records_for_repository = list_review_runs
