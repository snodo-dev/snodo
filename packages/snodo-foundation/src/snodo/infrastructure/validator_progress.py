"""Parse validator progress lines from a running job's log tail."""

from __future__ import annotations

import re
from typing import TypedDict


class ValidatorProgress(TypedDict):
    validator_id: str
    model: str | None
    decided_by: str | None
    probability: float | None
    runner_up: str | None
    state: str


_SELECTED = re.compile(
    r"^\s+(?P<id>[^:]+): model selected (?P<model>\S+) "
    r"\(decided_by=(?P<decided_by>[^,)]*)"
    r"(?:, sampled=true)?"
    r"(?:, p=(?P<probability>[0-9]+(?:\.[0-9]+)?))?"
    r"(?:, runner_up=(?P<runner_up>[^ ]+) \(p=[0-9]+(?:\.[0-9]+)?\))?\)$"
)
_STARTED = re.compile(r"^\s+(?P<id>[^:]+): started(?: \(model (?P<model>[^)]+)\))?$")
_FINISHED = re.compile(r"^\s+(?P<id>[^:]+): finished$")


def parse_validator_progress(log_tail: str) -> list[ValidatorProgress]:
    """Parse the runner's exact progress lines; absent details remain None."""
    parsed: dict[str, ValidatorProgress] = {}
    for line in log_tail.splitlines():
        match = _SELECTED.fullmatch(line)
        if match:
            validator_id = match.group("id")
            entry = parsed.setdefault(validator_id, _validator(validator_id))
            entry.update({
                "model": match.group("model"), "decided_by": match.group("decided_by") or None,
                "probability": _float(match.group("probability")),
                "runner_up": match.group("runner_up"), "state": "selecting",
            })
            continue
        match = _STARTED.fullmatch(line)
        if match:
            validator_id = match.group("id")
            entry = parsed.setdefault(validator_id, _validator(validator_id))
            entry["model"] = match.group("model") or entry["model"]
            if entry["state"] != "done":
                entry["state"] = "running"
            continue
        match = _FINISHED.fullmatch(line)
        if match:
            validator_id = match.group("id")
            entry = parsed.setdefault(validator_id, _validator(validator_id))
            entry["state"] = "done"
    return list(parsed.values())


def _validator(validator_id: str) -> ValidatorProgress:
    return {"validator_id": validator_id, "model": None, "decided_by": None,
            "probability": None, "runner_up": None, "state": "selecting"}


def _float(value: str | None) -> float | None:
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None
