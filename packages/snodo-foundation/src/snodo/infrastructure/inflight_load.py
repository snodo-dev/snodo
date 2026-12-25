"""Count live in-flight model calls per configured candidate across all jobs.

Read-only and cheap: lists ``<project root>/.snodo/jobs`` once, opens only job
folders that contain ``inflight.json`` through ``read_calls``, and never reads
``state.json`` or history, writes anything, or takes a lock.

Model matching rule (same as ``model_history``): the recorded model is the
string litellm received, which may differ from the configured candidate name
(for example a provider prefix). A recorded model counts for a requested
candidate when it equals the requested name exactly, or when exactly one
requested candidate ends with ``"/" + recorded model``. No match or more than
one match is ignored.

Returns ``None`` when the jobs folder is missing or cannot be listed, or when
anything unexpected happens, so a failure never reads as idle. A job folder
that cannot be read is skipped while the other jobs still count.
"""

from __future__ import annotations

import math
import time
from datetime import UTC, datetime
from pathlib import Path

from snodo.infrastructure.inflight_calls import FILENAME, read_calls


def _parse_now(value):
    if value is None:
        return time.time()
    if isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        parsed = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        try:
            return parsed.timestamp()
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    return None


def _parse_started(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    try:
        return parsed.timestamp()
    except (OverflowError, OSError, ValueError):
        return None


def _match_model(recorded, allowed):
    if not isinstance(recorded, str) or not recorded:
        return None
    if recorded in allowed:
        return recorded
    matches = [candidate for candidate in allowed if candidate.endswith("/" + recorded)]
    if len(matches) != 1:
        return None
    return matches[0]


def count_inflight_by_model(
    project_root,
    models,
    now=None,
    max_age_seconds=1800,
) -> dict[str, int] | None:
    """Return the number of live in-flight calls for each requested model."""
    try:
        current = _parse_now(now)
        if current is None:
            return None
        max_age = float(max_age_seconds)
        if not math.isfinite(max_age):
            return None
        requested = list(models)
        counts = {model: 0 for model in requested}
        allowed = set(requested)
        jobs_dir = Path(project_root) / ".snodo" / "jobs"
        entries = list(jobs_dir.iterdir())
        for job_dir in entries:
            try:
                if not job_dir.is_dir():
                    continue
                if not (job_dir / FILENAME).is_file():
                    continue
                calls = read_calls(job_dir, now=current)
            except Exception:
                continue
            for call in calls:
                try:
                    if not isinstance(call, dict):
                        continue
                    started = _parse_started(call.get("started_at"))
                    if started is None or current - started > max_age:
                        continue
                    matched = _match_model(call.get("model"), allowed)
                    if matched is None:
                        continue
                    counts[matched] += 1
                except Exception:
                    continue
        return counts
    except Exception:
        return None
