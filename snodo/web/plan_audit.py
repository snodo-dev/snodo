"""Read a plan's audit timeline without locking or modifying the log."""

import heapq
import json
from datetime import datetime, timezone
from pathlib import Path


_EVENT_TYPES = {"plan_run", "dispatch", "validate", "task_merged"}


def read_plan_events(project_path, plan_name, task_ids, since=None, until=None, limit=2000):
    """Return the newest matching events in time order, bounded in memory.

    Bounds are inclusive epoch seconds. Task references can recur across plans;
    callers should provide run-specific time bounds to disambiguate them.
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
            entry = (t, index, compact)
            if len(newest) < limit:
                heapq.heappush(newest, entry)
            elif entry[:2] > newest[0][:2]:
                heapq.heapreplace(newest, entry)
    return [entry[2] for entry in sorted(newest)]
