"""Choose the model label the plan view shows for a validator.

Some validators make no model call of their own: the quality validator runs
the project's tests, and a cache-served verdict reuses an earlier answer.
This module turns a validator's type and the models recorded in a task's
validate audit events into the label shown next to its node.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import yaml

#: Label shown for the quality validator, which runs tests and calls no model.
NO_MODEL_TESTS = "no model (tests)"

_MAX_PROTOCOL_BYTES = 1024 * 1024


def validator_model_label(
    validator_id: str,
    validator_type: str | None,
    event_models: Mapping[str, object] | None,
) -> str | None:
    """Return the plan-view model label for one validator.

    A validator of type ``quality`` always gets :data:`NO_MODEL_TESTS`, even
    when an event carries a model for it. Any other validator gets the event
    model recorded for its id when that is a non-empty string, shortened
    after the last slash so the label never contains one; otherwise ``None``.
    """
    if validator_type == "quality":
        return NO_MODEL_TESTS
    if not isinstance(validator_id, str) or not isinstance(event_models, Mapping):
        return None
    model = event_models.get(validator_id)
    if not isinstance(model, str) or not model:
        return None
    short = model.rsplit("/", 1)[-1]
    return short or None


def _inside(path: Path, root: Path) -> Path | None:
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    return resolved if resolved.is_relative_to(root) else None


def protocol_validator_types(project_root) -> dict[str, str]:
    """Return the validator id-to-type map from ``.snodo/protocol.yml``.

    A missing, unsafe, oversized or malformed file yields an empty dict; this
    reader never raises.
    """
    try:
        project = Path(project_root)
        root = (project / ".snodo").resolve(strict=True)
    except (OSError, RuntimeError, TypeError, ValueError):
        return {}
    path = _inside(root / "protocol.yml", root)
    if path is None:
        return {}
    try:
        if not path.is_file():
            return {}
        with path.open("rb") as stream:
            raw = stream.read(_MAX_PROTOCOL_BYTES + 1)
        if len(raw) > _MAX_PROTOCOL_BYTES:
            return {}
        data = yaml.safe_load(raw.decode("utf-8"))
    except (OSError, UnicodeError, ValueError, TypeError, yaml.YAMLError, RecursionError):
        return {}
    entries = data.get("validators") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return {}
    types = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        validator_id = entry.get("validator_id")
        validator_type = entry.get("validator_type")
        if isinstance(validator_id, str) and isinstance(validator_type, str):
            types[validator_id] = validator_type
    return types
