"""Read a project protocol into the fixed fields the dashboard can show.

This module deliberately projects the same fields as
``snodo.web.protocol.protocol_view`` without importing the web package: the
dashboard is an app-layer consumer of the protocol model, not of the web UI.
Keep the two projections aligned when either adds a displayed field.
"""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from typing import Any

from snodo.protocol_validation import validate_protocol
from snodo.protocols import load_protocol

_MISSING = "Protocol file not found or could not be read."
_INVALID = "Protocol file is invalid."


def protocol_snapshot(project_root: str | Path) -> dict[str, Any]:
    """Return parsed protocol fields, or a generic error, without output."""
    path = Path(project_root) / ".snodo" / "protocol.yml"
    try:
        _ = path.read_bytes()
    except OSError:
        return {"error": _MISSING}
    except Exception:
        return {"error": _INVALID}

    # load_protocol reports parse failures and well-formedness warnings by
    # printing to stdout/stderr. Called from a dashboard background thread
    # that output would corrupt the terminal, so capture both streams around
    # the load; the sink is discarded and the caller only sees the result.
    sink = StringIO()
    try:
        with redirect_stdout(sink), redirect_stderr(sink):
            try:
                findings = validate_protocol(path)
                if findings:
                    return {"error": _INVALID}
                protocol = load_protocol(path)
            except Exception:
                return {"error": _INVALID}
    except Exception:
        return {"error": _INVALID}
    if protocol is None:
        return {"error": _INVALID}

    try:
        modes = [
            {"id": mode.mode_id, "name": mode.name, "tools": mode.tools,
             "concurrency": mode.concurrency, "validators": mode.validators}
            for mode in protocol.modes
        ]
        memberships = {validator.validator_id: [] for validator in protocol.validators}
        for mode in protocol.modes:
            for validator_id in mode.validators:
                if validator_id in memberships:
                    memberships[validator_id].append(mode.mode_id)
        validators = [
            {"id": validator.validator_id, "type": validator.validator_type,
             "phase": validator.evaluation_phase, "scope": validator.scope,
             "severity_cap": validator.severity_cap.value if validator.severity_cap else None,
             "tools": validator.tools, "check_tool_access": validator.check_tool_access,
             "criteria": validator.criteria, "modes": memberships[validator.validator_id]}
            for validator in protocol.validators
        ]
        execution = protocol.execution
        return {
            "protocol": {"id": protocol.protocol_id, "name": protocol.name,
                         "version": protocol.version, "initial_mode": protocol.initial_mode,
                         "effective_delivery": protocol.delivery_for(protocol.initial_mode),
                         "disagreement_policy": protocol.disagreement_policy.value},
            "modes": modes,
            "validators": validators,
            "execution": {
                "max_retries": execution.max_retries,
                "branch_ttl_days": execution.branch_ttl_days,
                "max_recovery_depth": execution.max_recovery_depth,
                "max_total_fix_attempts": execution.max_total_fix_attempts,
                "branch_prefix": execution.branch_prefix,
                "base_branch": execution.base_branch,
                "delivery": execution.delivery,
                "auto_merge": execution.auto_merge,
                "parallel_runs": protocol.queue.parallel_runs,
                "non_blocking": protocol.queue.non_blocking,
            },
        }
    except Exception:
        return {"error": _INVALID}
