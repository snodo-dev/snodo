"""Read coder-model selection sources from a plan run's log."""

import re
from pathlib import Path

_READ_WINDOW = 256 * 1024
_JOB_ID = re.compile(r"j_[0-9a-f]+\Z")
# Kept in sync with snodo.coder_model_selection.format_coder_model_log_line.
_MODEL_LINE = re.compile(r"coder model: (.*?) \(source: (.*?)\)\s*\Z")


def coder_source(project_path, parent_job, model):
    """Return the latest source for an exact model match, or an empty string."""
    try:
        if not isinstance(parent_job, str) or not _JOB_ID.fullmatch(parent_job):
            return ""
        log = Path(project_path) / ".snodo" / "jobs" / parent_job / "stdout.log"
        with log.open("rb") as stream:
            stream.seek(0, 2)
            start = max(0, stream.tell() - _READ_WINDOW)
            stream.seek(start)
            data = stream.read(_READ_WINDOW)
        if start:
            # The window may begin in the middle of a line; do not match a fragment.
            _, separator, data = data.partition(b"\n")
            if not separator:
                return ""
        for line in reversed(data.decode("utf-8", errors="replace").splitlines()):
            match = _MODEL_LINE.fullmatch(line)
            if match and match.group(1) == model:
                return match.group(2).strip()
    except Exception:
        # This is a best-effort, read-only view of a potentially changing log.
        return ""
    return ""
