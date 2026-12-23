"""Read a plan's audit timeline without locking or modifying the log."""

import heapq
import json
from datetime import datetime, timezone
from pathlib import Path


_EVENT_TYPES = {"plan_run", "dispatch", "validate", "task_merged"}


def read_plan_events(project_path, plan_name, task_ids, since=None, until=None, limit=2000):
    """Return the newest matching events in time order, bounded in memory.

    Bounds are inclusive epoch seconds. Task references can recur across plans;
    callers should provide run-specific time bounds to help disambiguate them.
    """
    if limit <= 0:
        return []
    refs = set(task_ids)
    refs.add(plan_name)
    newest = []
    try:
        log = (Path(project_path) / ".snodo" / "audit.log").open("rb")
    except FileNotFoundError:
        return []
    with log:
        for index, line in enumerate(log):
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
            entry = (t, index, compact, data.get("plan_name"))
            if len(newest) < limit:
                heapq.heappush(newest, entry)
            elif entry[:2] > newest[0][:2]:
                heapq.heapreplace(newest, entry)
    ordered = sorted(newest)
    foreign_merges = {}
    for t, _, event, event_plan in ordered:
        if (event["type"] == "task_merged" and isinstance(event["task"], str)
                and event_plan and event_plan != plan_name):
            foreign_merges[event["task"]] = t

    return [
        event for t, _, event, event_plan in ordered
        if event["type"] == "plan_run"
        or (event["type"] == "task_merged" and not event_plan)
        or not isinstance(event["task"], str)
        or event["task"] not in foreign_merges
        or t > foreign_merges[event["task"]]
    ]
