"""Best-effort local retention of failed quality-command output."""

import os
import tempfile
from pathlib import Path
from urllib.parse import quote

from snodo.infrastructure.inflight_calls import job_dir_for

MAX_OUTPUT_BYTES = 5 * 1024 * 1024
_OMITTED = b"\n... output omitted (over 5 MiB) ...\n"


def save_gate_output(context, validator_id: str, stdout: bytes, stderr: bytes) -> str | None:
    """Save output privately in an existing job folder; return its project-relative path."""
    try:
        job_id = getattr(context, "job_id", "") or os.environ.get("SNODO_JOB_ID", "")
        job_dir = job_dir_for(job_id)
        if job_dir is None:
            return None
        task = getattr(context, "task", None)
        depth = getattr(task, "depth", 0) or 0
        round_number = max(0, int(depth)) + 1
        # Percent encoding keeps identifiers legible without allowing path traversal.
        check = quote(str(validator_id), safe="")[:120] or "check"
        output = (stdout or b"") + (b"\n" if stdout and stderr and not stdout.endswith(b"\n") else b"") + (stderr or b"")
        if len(output) > MAX_OUTPUT_BYTES:
            available = MAX_OUTPUT_BYTES - len(_OMITTED)
            first = available // 2
            output = output[:first] + _OMITTED + output[-(available - first):]
        fd, name = tempfile.mkstemp(prefix=f"quality-{check}-round-{round_number}-", suffix=".log", dir=job_dir)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(output)
        except BaseException:
            try:
                Path(name).unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return Path(name).relative_to(job_dir.parent.parent.parent).as_posix()
    except (OSError, ValueError, TypeError):
        return None
