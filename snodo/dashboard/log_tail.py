"""Textual-free, bounded follower for a job's stdout log."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator
from pathlib import Path

INITIAL_TAIL_BYTES = 256 * 1024
DEFAULT_POLL_INTERVAL = 0.5
DEFAULT_WAIT_SECONDS = 5.0


def follow_job_log(
    project_root: str | Path,
    job_id: str,
    *,
    poll_interval: float = DEFAULT_POLL_INTERVAL,
    wait_seconds: float = DEFAULT_WAIT_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    cancelled: Callable[[], bool] = lambda: False,
) -> Iterator[str | None]:
    """Yield complete log lines, then ``None`` if no log appeared in time.

    Starts at a line-aligned tail no larger than 256 KiB. ``clock`` and
    ``sleep`` are injectable so callers can test timing without waiting.
    """
    job_dir = Path(project_root) / ".snodo" / "jobs" / job_id
    log_path = job_dir / "stdout.log"
    state_path = job_dir / "state.json"
    deadline = clock() + wait_seconds
    while not log_path.exists() and clock() < deadline and not cancelled():
        sleep(min(poll_interval, max(0.0, deadline - clock())))
    if cancelled():
        return
    if not log_path.exists():
        yield None
        return

    offset = 0
    identity = None
    try:
        initial_stat = log_path.stat()
        identity = (initial_stat.st_dev, initial_stat.st_ino)
        size = initial_stat.st_size
        offset = max(0, size - INITIAL_TAIL_BYTES)
        with log_path.open("rb") as stream:
            if offset:
                stream.seek(offset)
                stream.readline()  # discard a possibly partial first line
                offset = stream.tell()
            while not cancelled():
                try:
                    current_size = log_path.stat().st_size
                except OSError:
                    current_size = 0
                try:
                    current_stat = log_path.stat()
                    current_identity = (current_stat.st_dev, current_stat.st_ino)
                except OSError:
                    current_identity = identity
                if current_size < offset or current_identity != identity:
                    offset = 0  # truncation/rotation
                    identity = current_identity
                try:
                    with log_path.open("rb") as stream:
                        stream.seek(offset)
                        data = stream.read()
                except OSError:
                    data = b""
                complete = data.rfind(b"\n") + 1
                if complete:
                    chunk = data[:complete]
                    offset += complete
                    for line in chunk.decode("utf-8", errors="replace").splitlines(keepends=True):
                        yield line
                status = ""
                try:
                    state = json.loads(state_path.read_text(encoding="utf-8"))
                    status = state.get("status", "") if isinstance(state, dict) else ""
                except (OSError, ValueError, TypeError):
                    pass
                from snodo.jobs import TERMINAL_STATUSES
                if status in TERMINAL_STATUSES:
                    try:
                        remainder = log_path.read_bytes()[offset:]
                    except OSError:
                        remainder = b""
                    # Terminal drain includes the final unterminated line.
                    if remainder:
                        yield remainder.decode("utf-8", errors="replace")
                    return
                sleep(poll_interval)
    except OSError:
        yield None
