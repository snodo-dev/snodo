"""Build the read-only cloud plan graph from a plan's files on disk.

The graph carries the same facts the local plan view reads: the plan, its
intent, waves with their dependencies, and each ticket's title, owned files,
status and attempts. It only reads project state; missing or malformed
optional files degrade to null or empty values instead of raising.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from snodo.infrastructure import plan_graph_delivery, plan_graph_validators, validator_model_fallback

GRAPH_VERSION = 1
MAX_INTENT_CHARS = 2_000
INTENT_TRUNCATION_MARKER = "… [truncated]"
MAX_TITLE_CHARS = 200
MAX_FILES = 40
MAX_ATTEMPTS = 10
MAX_GRAPH_BYTES = 200_000
TRUNCATED_FILE_LIMIT = 10
TRUNCATED_ATTEMPT_LIMIT = 3
SPEC_READ_BYTES = 64 * 1024

# Task ids carry dots ("1.1_task_spec_reader"), so dots are allowed after the
# first character. Plan names and task refs are checked before touching a path.
_NAME_PATTERN = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}\Z")
_SPEC_LINE = re.compile(
    r"^\s*Files that may change(?:\s*\([^)]*\))?\s*:\s*(.*)$", re.IGNORECASE
)
_TOKEN = re.compile(r"`([^`]+)`|\([^)]*\)|([^,\s`]+)")
_SECTION = re.compile(r"^(?:#{1,6}\s*)?[A-Z][A-Z \/&-]*:?[ \t]*$")
_FENCE_OR_RULE = re.compile(r"^(?:```.*|~~~.*|[-*_]{3,})$")


def _safe_name(value: Any) -> bool:
    return (
        isinstance(value, str)
        and ".." not in value
        and _NAME_PATTERN.fullmatch(value) is not None
    )


def _contained(path: Path, root: Path) -> Path | None:
    """Resolve *path* strictly and return it only when inside *root*."""
    try:
        resolved = path.resolve(strict=True)
        if resolved.is_relative_to(root) and resolved.is_file():
            return resolved
    except (OSError, RuntimeError):
        pass
    return None


def _read_yaml_file(path: Path, base: Path) -> dict | None:
    target = _contained(path, base)
    if target is None:
        return None
    try:
        text = target.read_text(encoding="utf-8")
        data = yaml.safe_load(text)
    except (OSError, UnicodeError, ValueError, yaml.YAMLError):
        return None
    return data if isinstance(data, dict) else None


def _read_json_file(path: Path, base: Path) -> dict | None:
    target = _contained(path, base)
    if target is None:
        return None
    try:
        text = target.read_text(encoding="utf-8")
        data = json.loads(text)
    except (OSError, UnicodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _find_plan(project: Path, plan_name: str) -> tuple[Path, dict] | None:
    if not _safe_name(plan_name):
        return None
    snodo = project / ".snodo"
    try:
        snodo_root = snodo.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    for folder in ("plans", "plans-archive"):
        root = snodo / folder
        try:
            plans_root = root.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if not plans_root.is_relative_to(snodo_root) or not plans_root.is_dir():
            continue
        try:
            plan_dir = (root / plan_name).resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if not plan_dir.is_relative_to(plans_root) or not plan_dir.is_dir():
            continue
        data = _read_yaml_file(plan_dir / "plan.yml", plan_dir)
        return (plan_dir, data) if data is not None else None
    return None


def _bounded_intent(intent: Any) -> str:
    text = str(intent or "")
    if len(text) <= MAX_INTENT_CHARS:
        return text
    return text[: MAX_INTENT_CHARS - len(INTENT_TRUNCATION_MARKER)] + INTENT_TRUNCATION_MARKER


def _read_spec(plan_dir: Path, wave_id: str, task_ref: str) -> str | None:
    if not _safe_name(task_ref):
        return None
    candidates: list[Path] = []
    if _safe_name(wave_id):
        candidates.append(plan_dir / f"wave_{wave_id}" / f"{task_ref}_task.md")
    try:
        for wave_dir in sorted(plan_dir.glob("wave_*")):
            candidates.append(wave_dir / f"{task_ref}_task.md")
    except OSError:
        pass
    seen: set[Path] = set()
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        try:
            resolved = candidate.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if not resolved.is_relative_to(plan_dir) or not resolved.is_file():
            continue
        try:
            with resolved.open("rb") as handle:
                data = handle.read(SPEC_READ_BYTES + 1)
        except OSError:
            continue
        if len(data) > SPEC_READ_BYTES:
            data = data[:SPEC_READ_BYTES]
        try:
            return data.decode("utf-8")
        except UnicodeError:
            return None
    return None


def _clean_title_line(line: str) -> str | None:
    text = line.strip()
    if not text or _FENCE_OR_RULE.fullmatch(text):
        return None
    text = text.lstrip("#").strip()
    return text[:MAX_TITLE_CHARS] if text else None


def _title_from_spec(spec: str | None) -> str | None:
    if not spec:
        return None
    lines = spec.splitlines()
    for index, line in enumerate(lines):
        heading = line.strip().lstrip("#").strip().strip("*_").strip().rstrip(":").strip()
        if heading.upper() == "INTENT":
            for following in lines[index + 1 :]:
                text = following.strip()
                if not text:
                    continue
                if _SECTION.fullmatch(text):
                    return None
                title = _clean_title_line(following)
                if title is not None:
                    return title
            return None
    for index, line in enumerate(lines):
        if _SPEC_LINE.match(line):
            for following in lines[index + 1 :]:
                if following.strip():
                    return _clean_title_line(following) or following.strip()[:MAX_TITLE_CHARS]
            return None
    return None


def _owned_files(spec: str | None, project: Path) -> list[str]:
    if not spec:
        return []
    line = next((line for line in spec.splitlines() if line.strip()), "")
    match = _SPEC_LINE.match(line)
    if not match:
        return []
    root = project.resolve()
    paths: list[str] = []
    for token in _TOKEN.finditer(match.group(1)):
        path = (token.group(1) or token.group(2) or "").rstrip(".").replace("\\", "/")
        if not path or path.startswith("/") or re.match(r"^[A-Za-z]:", path):
            continue
        pure = PurePosixPath(path)
        if ".." in pure.parts or not pure.parts:
            continue
        try:
            if not (root / str(pure)).resolve().is_relative_to(root):
                continue
        except (OSError, RuntimeError, ValueError):
            continue
        paths.append(str(pure))
        if len(paths) == MAX_FILES:
            break
    return paths


def _timestamp(value: Any) -> int | float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    return None


def _halt_type(record: dict) -> str | None:
    halt = record.get("halt")
    if isinstance(halt, dict):
        for key in ("halt_type", "status"):
            value = halt.get(key)
            if isinstance(value, str) and value:
                return value
    value = record.get("halt_type")
    return value if isinstance(value, str) and value else None


def _attempt_from_record(record: dict) -> dict:
    status = record.get("status")
    return {
        "started_at": _timestamp(record.get("started_at")),
        "completed_at": _timestamp(record.get("completed_at")),
        "status": status if isinstance(status, str) else None,
        "halt_type": _halt_type(record),
    }


def _task_attempts(project: Path, task_ref: str) -> list[dict]:
    if not _safe_name(task_ref):
        return []
    tasks_dir = project / ".snodo" / "tasks"
    try:
        snodo_root = (project / ".snodo").resolve(strict=True)
        tasks_root = tasks_dir.resolve(strict=True)
    except (OSError, RuntimeError):
        return []
    if not tasks_root.is_relative_to(snodo_root):
        return []
    task_dir = tasks_dir / task_ref
    try:
        root = task_dir.resolve(strict=True)
    except (OSError, RuntimeError):
        return []
    if root.parent != tasks_root or not root.is_dir():
        return []
    paths: list[Path] = []
    try:
        attempts_dir = task_dir / "attempts"
        for path in sorted(attempts_dir.glob("*.json")):
            if _contained(path, root) is not None:
                paths.append(path)
    except OSError:
        pass
    state = task_dir / "state.json"
    if _contained(state, root) is not None:
        paths.append(state)
    records: list[dict] = []
    for path in paths:
        record = _read_json_file(path, root)
        if record is not None:
            records.append(_attempt_from_record(record))
    records.sort(key=lambda item: (item["started_at"] is None, item["started_at"] or 0))
    return records[-MAX_ATTEMPTS:]


def _task_status(entry: Any) -> str:
    if isinstance(entry, str):
        return entry if entry else "pending"
    if isinstance(entry, dict):
        status = entry.get("status")
        if isinstance(status, str) and status:
            return status
    return "pending"


def _validator_type(validator_types: Any, validator_id: Any) -> str | None:
    if not isinstance(validator_types, dict) or not isinstance(validator_id, str):
        return None
    value = validator_types.get(validator_id)
    return value if isinstance(value, str) else None


def _validator_model_label(
    validator_id: Any,
    validator_type: str | None,
    usage_model: Any,
    event_models: Any,
) -> str | None:
    if validator_type != "quality" and isinstance(usage_model, str) and usage_model:
        return usage_model
    return validator_model_fallback.validator_model_label(
        validator_id,
        validator_type,
        event_models if isinstance(event_models, dict) else {},
    )


def _normalize_validators(
    raw: Any,
    outcomes: dict,
    validator_types: Any = None,
    event_models: Any = None,
) -> list[dict]:
    entries: list[dict] = []
    seen: set = set()
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            validator_id = item.get("id") if item.get("id") is not None else item.get("validator_id")
            outcome = outcomes.get(validator_id, item.get("outcome")) if validator_id in outcomes else item.get("outcome")
            validator_type = _validator_type(validator_types, validator_id)
            category = item.get("category")
            if category is None:
                category = validator_type
            entries.append({
                "id": validator_id,
                "category": category,
                "model": _validator_model_label(
                    validator_id, validator_type, item.get("model"), event_models
                ),
                "decided_by": item.get("decided_by"),
                "probability": item.get("probability"),
                "outcome": outcome,
            })
            if validator_id is not None:
                seen.add(validator_id)
    for validator_id, outcome in outcomes.items():
        if validator_id in seen:
            continue
        validator_type = _validator_type(validator_types, validator_id)
        entries.append({
            "id": validator_id,
            "category": validator_type,
            "model": _validator_model_label(
                validator_id, validator_type, None, event_models
            ),
            "decided_by": None,
            "probability": None,
            "outcome": outcome,
        })
        seen.add(validator_id)
    if isinstance(event_models, dict):
        for validator_id in event_models:
            if validator_id in seen:
                continue
            validator_type = _validator_type(validator_types, validator_id)
            entries.append({
                "id": validator_id,
                "category": validator_type,
                "model": _validator_model_label(
                    validator_id, validator_type, None, event_models
                ),
                "decided_by": None,
                "probability": None,
                "outcome": None,
            })
            seen.add(validator_id)
    return entries


def validators_for_task(project_root, plan_name: str, task_ref: str):
    """Call the validators module, allowing either layer to be patched."""
    return plan_graph_validators.validators_for_task(project_root, plan_name, task_ref)


def delivery_for_task(project_root, plan_name: str, task_ref: str):
    """Call the delivery module, allowing either layer to be patched."""
    return plan_graph_delivery.delivery_for_task(project_root, plan_name, task_ref)


def _build_task(project: Path, project_root: Any, plan_dir: Path, plan_name: str, wave_id: str, task_ref: str, statuses: dict) -> dict:
    spec = _read_spec(plan_dir, wave_id, task_ref)
    try:
        validators_result = validators_for_task(project_root, plan_name, task_ref)
        job_id, raw_validators = validators_result
    except Exception:
        job_id, raw_validators = None, []
    delivery_failed = False
    try:
        delivery = delivery_for_task(project_root, plan_name, task_ref)
    except Exception:
        delivery = {}
        delivery_failed = True
    if not isinstance(delivery, dict):
        delivery = {}
        delivery_failed = True
    outcomes = delivery.get("outcomes")
    if not isinstance(outcomes, dict):
        outcomes = {}
    event_models = delivery.get("models")
    if not isinstance(event_models, dict):
        event_models = {}
    protocol_types = None
    try:
        candidate_types = validator_model_fallback.protocol_validator_types(project_root)
        if isinstance(candidate_types, dict):
            protocol_types = candidate_types
    except Exception:
        protocol_types = None
    if delivery_failed or protocol_types is None:
        validators = _normalize_validators(raw_validators, outcomes)
    else:
        validators = _normalize_validators(
            raw_validators, outcomes, protocol_types, event_models
        )
    return {
        "task_ref": task_ref,
        "title": _title_from_spec(spec),
        "files": _owned_files(spec, project),
        "status": _task_status(statuses.get(task_ref)),
        "attempts": _task_attempts(project, task_ref),
        "job_id": job_id,
        "merge_sha": delivery.get("merge_sha"),
        "coder": delivery.get("coder"),
        "validators": validators,
    }


def _encoded_size(graph: dict) -> int:
    return len(json.dumps(graph).encode("utf-8"))


def _apply_size_guard(graph: dict) -> dict:
    if _encoded_size(graph) <= MAX_GRAPH_BYTES:
        return graph
    reduced = False
    for wave in graph.get("waves", []):
        for task in wave.get("tasks", []):
            files = task.get("files")
            if isinstance(files, list) and len(files) > TRUNCATED_FILE_LIMIT:
                task["files"] = files[:TRUNCATED_FILE_LIMIT]
                reduced = True
    if _encoded_size(graph) <= MAX_GRAPH_BYTES:
        if reduced:
            graph["truncated"] = True
        return graph
    for wave in graph.get("waves", []):
        for task in wave.get("tasks", []):
            attempts = task.get("attempts")
            if isinstance(attempts, list) and len(attempts) > TRUNCATED_ATTEMPT_LIMIT:
                task["attempts"] = attempts[-TRUNCATED_ATTEMPT_LIMIT:]
                reduced = True
    if reduced:
        graph["truncated"] = True
    return graph


def build_plan_graph(project_root, plan_name, queue=None):
    """Return the plan graph for *plan_name*, or ``None`` if unreadable."""
    project = Path(project_root)
    found = _find_plan(project, plan_name)
    if found is None:
        return None
    plan_dir, plan_data = found
    status_data = _read_json_file(plan_dir / "status.json", plan_dir) or {}
    raw_tasks = status_data.get("tasks")
    statuses = raw_tasks if isinstance(raw_tasks, dict) else {}
    integration = status_data.get("integration")
    branch = integration.get("branch") if isinstance(integration, dict) else None
    integration_branch = branch if isinstance(branch, str) else None
    intent_ref = plan_data.get("intent_ref")
    intent_ref = intent_ref if isinstance(intent_ref, str) else None
    waves = []
    raw_waves = plan_data.get("waves")
    if not isinstance(raw_waves, list):
        raw_waves = []
    for wave in raw_waves:
        if not isinstance(wave, dict):
            continue
        raw_id = wave.get("id")
        wave_id = str(raw_id) if raw_id is not None else ""
        raw_deps = wave.get("depends_on", [])
        depends_on = [str(dep) for dep in raw_deps if dep is not None] if isinstance(raw_deps, list) else []
        tasks = []
        raw_tasks_list = wave.get("tasks")
        if isinstance(raw_tasks_list, list):
            for raw_task in raw_tasks_list:
                if raw_task is None:
                    continue
                task_ref = str(raw_task)
                tasks.append(_build_task(project, project_root, plan_dir, plan_name, wave_id, task_ref, statuses))
        waves.append({"wave_id": wave_id, "depends_on": depends_on, "tasks": tasks})
    graph = {
        "graph_version": GRAPH_VERSION,
        "plan_name": plan_name,
        "intent_ref": intent_ref,
        "intent": _bounded_intent(plan_data.get("intent")),
        "queue": queue,
        "integration_branch": integration_branch,
        "waves": waves,
    }
    return _apply_size_guard(graph)


def _strip_timestamps(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _strip_timestamps(item)
            for key, item in value.items()
            if key not in ("started_at", "completed_at")
        }
    if isinstance(value, list):
        return [_strip_timestamps(item) for item in value]
    return value


def plan_graph_digest(graph):
    """Return a stable SHA-256 hex digest with attempt timestamps removed."""
    stable = _strip_timestamps(graph)
    payload = json.dumps(stable, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
