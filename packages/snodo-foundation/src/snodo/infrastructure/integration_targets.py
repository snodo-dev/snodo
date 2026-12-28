"""Read integration targets from a project's protocol and user home."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

import snodo.paths as _paths
import snodo.project as _project
from snodo.compiler.models import IntegrationTarget
from snodo.config import ConfigError, ConfigManager
from snodo.protocols import load_protocol


def resolve_home() -> Path:
    return _paths.resolve_home()


def get_project_id(project_root: str) -> tuple[str, str]:
    return _project.get_project_id(project_root)


def _dispatcher_target(target: IntegrationTarget) -> dict[str, Any]:
    identity = f"{target.plugin}:{target.name}"
    settings = deepcopy(target.settings)
    if target.category == "trackers":
        settings["tracker"] = target.plugin
        settings["tracker_identity"] = identity
    return {
        "plugin": target.plugin,
        "name": target.name,
        "enabled": target.enabled,
        "identity": identity,
        "settings": settings,
    }


def _entry_error(path: Path, position: int, detail: str) -> ValueError:
    return ValueError(
        f"Invalid integration target entry at position {position} in {path}: {detail}"
    )


def _validation_detail(error: ValidationError) -> str:
    details = []
    for item in error.errors():
        location = ".".join(str(part) for part in item.get("loc", ())) or "entry"
        message = str(item.get("msg", "invalid value"))
        details.append(f"{location}: {message}")
    return "; ".join(details) or "invalid target"


def _user_targets_path(home: Path) -> Path:
    try:
        configured = ConfigManager(config_dir=home).get_integrations_file()
    except ConfigError as exc:
        raise ValueError(str(exc)) from None
    if configured is None:
        return home / "integrations.yml"
    if not configured.exists():
        raise ValueError(f"Configured integrations file does not exist: {configured}")
    return configured


def _load_user_targets(
    project_root: str | Path, category: str
) -> list[IntegrationTarget]:
    user_path = _user_targets_path(resolve_home())
    if not user_path.exists():
        return []

    try:
        with open(user_path, encoding="utf-8") as handle:
            data = yaml.safe_load(handle)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        location = (
            f" (line {mark.line + 1}, column {mark.column + 1})"
            if mark is not None
            else ""
        )
        raise ValueError(f"Malformed YAML in {user_path}{location}") from None
    except OSError:
        raise ValueError(f"Unable to read integration targets file: {user_path}") from None

    if not isinstance(data, dict) or not isinstance(data.get("integrations"), list):
        raise ValueError(
            f"Malformed integration targets file {user_path}: expected a top-level "
            "'integrations' list"
        )

    project_id, _ = get_project_id(str(project_root))
    targets: list[IntegrationTarget] = []
    seen: dict[tuple[str, str, str], int] = {}
    for position, entry in enumerate(data["integrations"], start=1):
        if not isinstance(entry, dict):
            raise _entry_error(user_path, position, "expected a mapping")
        if "project_name" not in entry:
            raise _entry_error(user_path, position, "missing required 'project_name'")
        project_name = entry["project_name"]
        if not isinstance(project_name, str) or not project_name.strip():
            raise _entry_error(
                user_path, position, "'project_name' must be a non-empty string"
            )
        if project_name != project_id:
            continue

        payload = {
            key: value for key, value in entry.items() if key != "project_name"
        }
        try:
            target = IntegrationTarget.model_validate(payload)
        except ValidationError as exc:
            raise _entry_error(
                user_path, position, _validation_detail(exc)
            ) from None

        key = (target.category, target.plugin, target.name)
        if key in seen:
            raise _entry_error(
                user_path,
                position,
                f"duplicate target {target.plugin}:{target.name} for category "
                f"{target.category!r} (first defined at position {seen[key]})",
            )
        seen[key] = position
        if target.category == category:
            targets.append(target)
    return targets


def load_integration_targets(
    project_root: str | Path, category: str
) -> list[dict[str, Any]]:
    """Return merged integration targets for *category* as dispatcher-ready mappings.

    Targets come from two sources. The project protocol's ``integrations`` list
    provides shared defaults. A user-level integrations file in the snodo home
    (from ``resolve_home()``) may supply targets for the project whose canonical
    id (from ``get_project_id()``) matches an entry's ``project_name``. The file
    defaults to ``integrations.yml``; ``integrations_file`` in ``config.yml``
    names another path (with ``~`` expanded and relative paths resolved against
    the snodo home). A missing default file changes nothing; a configured path
    that does not exist is an error.

    Entries are matched by (category, plugin, name). A user entry replaces the
    whole protocol target with the same key, so ``enabled: false`` switches a
    shared target off for that person; a new key is appended after the protocol
    targets. Credentials are intentionally not resolved here; plugins remain
    responsible for their own credential sources.
    """
    protocol_path = Path(project_root) / ".snodo" / "protocol.yml"
    protocol = load_protocol(protocol_path)
    if protocol is None:
        raise ValueError(f"Unable to load protocol file: {protocol_path}")

    merged: list[dict[str, Any]] = []
    positions: dict[tuple[str, str, str], int] = {}
    for target in protocol.integrations:
        if target.category != category:
            continue
        key = (target.category, target.plugin, target.name)
        positions[key] = len(merged)
        merged.append(_dispatcher_target(target))

    for target in _load_user_targets(project_root, category):
        key = (target.category, target.plugin, target.name)
        mapping = _dispatcher_target(target)
        if key in positions:
            merged[positions[key]] = mapping
        else:
            positions[key] = len(merged)
            merged.append(mapping)
    return merged
