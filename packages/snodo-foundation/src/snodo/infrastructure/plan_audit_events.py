"""Read a plan's audit timeline from the project audit log and its archives."""

import heapq
import json
from datetime import datetime, timezone
from pathlib import Path

from snodo.infrastructure.audit_archives import list_audit_archives


_EVENT_TYPES = {"plan_run", "dispatch", "validate", "task_merged"}


def _ref_markers(refs):
    """Return byte markers that can identify a line mentioning any ref.

    None means the refs are not all strings, so every line must be parsed.
    """
    markers = set()
    for ref in refs:
        if not isinstance(ref, str):
            return None
        try:
            markers.add(ref.encode("utf-8"))
            markers.add(json.dumps(ref, ensure_ascii=True)[1:-1].encode("utf-8"))
            markers.add(json.dumps(ref, ensure_ascii=False)[1:-1].encode("utf-8"))
        except (UnicodeEncodeError, ValueError):
            return None
    return markers


def _compact_results(value):
    """Keep only the validator verdict fields the stage view needs."""
    if not isinstance(value, list):
        return []
    results = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        validator_id = entry.get("validator_id")
        if not isinstance(validator_id, str) or not validator_id:
            continue
        compact = {"validator_id": validator_id}
        for key in ("severity", "severity_original", "justification", "model"):
            item = entry.get(key)
            compact[key] = item if isinstance(item, str) else None
        reused = entry.get("reused")
        compact["reused"] = reused if isinstance(reused, bool) else None
        results.append(compact)
    return results


def read_plan_events(project_path, plan_name, task_ids, since=None, until=None, limit=2000,
                     include_results=False):
    """Return the newest matching events in time order, bounded in memory.

    Bounds are inclusive epoch seconds. Task references can recur across plans;
    callers should provide run-specific time bounds to help disambiguate them.
    Events come from the active log and its newest rotated archives. Validator
    result entries are included only when ``include_results`` is true, so the
    default plan detail payload never carries verdict text.
    """
    if limit <= 0:
        return []
    refs = set(task_ids)
    refs.add(plan_name)
    markers = _ref_markers(refs)
    newest = []
    log_path = Path(project_path) / ".snodo" / "audit.log"
    archives = list_audit_archives(log_path, since=since)
    paths = list(reversed(archives))
    paths.append(log_path)
    sequence = 0
    for path in paths:
        try:
            log = path.open("rb")
        except OSError:
            continue
        with log:
            try:
                for line in log:
                    sequence += 1
                    if markers is not None and not any(marker in line for marker in markers):
                        continue
                    try:
                        event = json.loads(line)
                        if not isinstance(event, dict):
                            continue
                        event_type = event.get("event_type")
                        data = event.get("data")
                        if not isinstance(event_type, str) or event_type not in _EVENT_TYPES or not isinstance(data, dict):
                            continue
                        task = data.get("task_ref")
                        if data.get("plan_name") != plan_name and (not isinstance(task, str) or task not in refs):
                            continue
                        timestamp = datetime.fromisoformat(event["timestamp"])
                        if timestamp.tzinfo is None:
                            timestamp = timestamp.replace(tzinfo=timezone.utc)
                        t = timestamp.timestamp()
                    except (ValueError, TypeError, KeyError, OverflowError, OSError, UnicodeDecodeError):
                        continue
                    if (since is not None and t < since) or (until is not None and t > until):
                        continue
                    validators = data.get("validators_invoked")
                    coder = data.get("coder_model") or data.get("coder")
                    compact = {
                        "t": t,
                        "type": event_type,
                        "task": task,
                        "phase": data.get("phase"),
                        "outcome": data.get("outcome"),
                        "validators": validators if isinstance(validators, list) else [],
                        "branch": data.get("branch"),
                        "merge_sha": data.get("merge_sha"),
                        "coder": coder if isinstance(coder, str) else None,
                    }
                    if event_type == "task_merged":
                        for key in ("files_changed", "insertions", "deletions"):
                            value = data.get(key)
                            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                                compact[key] = value
                    if include_results and event_type == "validate":
                        compact["results"] = _compact_results(data.get("results"))
                    is_plan_delivery = (
                        event_type == "task_merged"
                        and task == plan_name
                        and data.get("plan_wave") is None
                        and data.get("plan_name") in (None, plan_name)
                    )
                    entry = (t, sequence, compact, data.get("plan_name"), is_plan_delivery)
                    if len(newest) < limit:
                        heapq.heappush(newest, entry)
                    elif entry[:2] > newest[0][:2]:
                        heapq.heapreplace(newest, entry)
            except OSError:
                continue
    ordered = sorted(newest)
    foreign_merges = {}
    for t, _, event, event_plan, _ in ordered:
        if (event["type"] == "task_merged" and isinstance(event["task"], str)
                and event_plan and event_plan != plan_name):
            foreign_merges[event["task"]] = t

    return [
        event for t, _, event, event_plan, is_plan_delivery in ordered
        if event["type"] == "plan_run"
        or is_plan_delivery
        or (event["type"] == "task_merged" and not event_plan)
        or not isinstance(event["task"], str)
        or event["task"] not in foreign_merges
        or t > foreign_merges[event["task"]]
    ]
