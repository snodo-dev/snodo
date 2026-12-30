"""Read-only view of everything the getting-started page shows.

``build_start_view(home=None)`` returns one plain dictionary read from what is
really on disk: the six steps and where the person is, the model-access
choices and stored providers, the configured model roles, the shipped
starters, the chosen project and its folder checks, its house rules, the
agents found on this computer with the words to say to them, and whether
snodo cloud is on or was declined.

The shape of the answer is::

    {
      "steps": [
        {"id": str, "title": str, "done": bool, "fact": str,
         "missing": [str], "commands": [str]},
        ...  # six, in order
      ],
      "current": str | None,  # id of the first step not done
      "access": {
        "free": [
          {"name": str, "label": str, "key_url": str, "limits": str},
          ...  # NVIDIA, OpenRouter
        ],
        "other": [str],   # other provider names
        "stored": [str],  # provider names that have a key
      },
      "models": {
        "roles": [
          {"role": str, "label": str, "model": str | None},
          ...  # coder, validator, classifier, recon
        ],
        "chosen": bool,  # the person's own config names a model
        "answered_before": bool,  # models answered for this exact config
      },
      "starters": [
        {"id": str, "summary": str, "folder": str},
        ...  # proposed folder under the person's home folder
      ],
      "project": None | {
        "path": str,
        "starter": str | None,
        "checks": [{"sentence": str, "ok": bool, "commands": [str]}],
      },
      "rules": None | {
        "test_command": str | None,
        "test_command_editable": bool,
        "trust_warning": str,
        "set_up": bool,
      },
      "agents": [
        {"name": str, "state": "connected" | "new" | "unreadable",
         "start_command": str | None},
      ],
      "texts": None | {"first": str | None, "second": str | None},
      "cloud": {"on": bool, "declined": bool},
    }

``rules`` is ``None`` without a chosen project. ``texts`` is ``None`` without
a chosen project; for a project of one's own ``second`` is ``None``.
``models.chosen`` is true when the person's own config file names a default
model or a model for at least one role, read from the file as it is on disk
without the built-in values. A config file that cannot be read is ``chosen``
true as well, so the page never replaces something it could not read.
``state`` is a word for this page only.

It only reads: no model call, no network call and nothing is written. No key,
token, name of a person or email is put in the answer. A part that cannot be
read becomes ``None`` or empty and never stops the rest.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from snodo.config import ConfigManager
from snodo.paths import resolve_home
from snodo.start import (
    agent_step,
    free_models,
    models_step,
    project_step,
    steps as steps_module,
)
from snodo.start.memory import StartMemory, load_start
from snodo.start.project_checks import check_folder
from snodo.start.starters import list_starters

__all__ = ["build_start_view"]

_ROLE_ORDER = ("coder", "validator", "classifier", "recon")


def _label(role: str) -> str:
    raw = models_step._ROLE_LABELS.get(role, role)
    text = str(raw or role)
    return text[:1].upper() + text[1:]


def _load_config(manager: ConfigManager) -> dict[str, Any] | None:
    try:
        config = manager.load()
    except Exception:
        return None
    return config if isinstance(config, dict) else {}


def _signed_in(home: Path) -> bool:
    try:
        state = steps_module._oauth_state(home)
        return bool(steps_module._signed_in_cloud(state))
    except Exception:
        return False


def _steps_view(home: Path) -> tuple[list[dict[str, Any]], str | None]:
    try:
        steps = list(steps_module.read_steps(home))
    except Exception:
        return [], None
    rows: list[dict[str, Any]] = []
    current: str | None = None
    for step in steps:
        try:
            step_id = str(getattr(step, "id", "") or "")
            title = str(getattr(step, "title", "") or "")
            done = bool(getattr(step, "done", False))
            fact = str(getattr(step, "fact", "") or "")
            missing = [
                str(item)
                for item in (getattr(step, "missing", ()) or ())
                if str(item)
            ]
            commands = [
                str(item)
                for item in (getattr(step, "commands", ()) or ())
                if str(item)
            ]
        except Exception:
            continue
        rows.append(
            {
                "id": step_id,
                "title": title,
                "done": done,
                "fact": fact,
                "missing": missing,
                "commands": commands,
            }
        )
        if not done and current is None:
            current = step_id or None
    return rows, current


def _free_providers() -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for name in free_models.PROVIDER_ORDER:
        try:
            provider = free_models.get_provider(name)
            if provider is None:
                continue
            rows.append(
                {
                    "name": str(provider.name),
                    "label": str(provider.label),
                    "key_url": str(provider.key_url),
                    "limits": str(provider.limits),
                }
            )
        except Exception:
            continue
    return rows


def _other_providers(home: Path, free_names: set[str]) -> list[str]:
    try:
        names = list(models_step.provider_choices(home))
    except Exception:
        names = list(models_step.OFFERED_PROVIDERS)
    result: list[str] = []
    for name in sorted({str(item) for item in names if str(item)}):
        if name in free_names:
            continue
        result.append(name)
    return result


def _stored_providers(
    manager: ConfigManager,
    config: dict[str, Any] | None,
    signed_in: bool,
) -> list[str]:
    try:
        names = steps_module._providers_available(
            manager, config if isinstance(config, dict) else {}, signed_in
        )
    except Exception:
        return []
    return sorted({str(name) for name in names if str(name)})


def _access_view(
    home: Path,
    manager: ConfigManager,
    config: dict[str, Any] | None,
    signed_in: bool,
) -> dict[str, Any]:
    free = _free_providers()
    free_names = {row["name"] for row in free}
    return {
        "free": free,
        "other": _other_providers(home, free_names),
        "stored": _stored_providers(manager, config, signed_in),
    }


def _section_model(
    llm: Any,
    role: str,
    default_model: str | None,
) -> str | None:
    section = None
    if isinstance(llm, dict):
        if role == "validator":
            section = llm.get("validator")
            if not isinstance(section, dict):
                section = llm.get("validator_llm")
        else:
            section = llm.get(role)
    if isinstance(section, dict):
        if role == "recon":
            models = section.get("models")
            if isinstance(models, list):
                for item in models:
                    if isinstance(item, str) and item.strip():
                        return item.strip()
                    if isinstance(item, dict):
                        value = item.get("model")
                        if isinstance(value, str) and value.strip():
                            return value.strip()
        value = section.get("model")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return default_model


def _section_names_model(section: Any) -> bool:
    if not isinstance(section, dict):
        return False
    value = section.get("model")
    if isinstance(value, str) and value.strip():
        return True
    models = section.get("models")
    if isinstance(models, list):
        for item in models:
            if isinstance(item, str) and item.strip():
                return True
            if isinstance(item, dict):
                value = item.get("model")
                if isinstance(value, str) and value.strip():
                    return True
    return False


def _names_model(config: Any) -> bool:
    if not isinstance(config, dict):
        return False
    for key in ("model", "default_model"):
        value = config.get(key)
        if isinstance(value, str) and value.strip():
            return True
    llm = config.get("llm")
    if not isinstance(llm, dict):
        return False
    for role in _ROLE_ORDER:
        if _section_names_model(llm.get(role)):
            return True
        if role == "validator" and _section_names_model(llm.get("validator_llm")):
            return True
    return False


def _config_chosen(
    manager: ConfigManager,
    config: dict[str, Any] | None,
) -> bool:
    if config is None:
        return True
    try:
        path = Path(str(manager.config_path))
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    except Exception:
        return True
    try:
        data = yaml.safe_load(text)
    except Exception:
        return True
    if data is None:
        return False
    if not isinstance(data, dict):
        return True
    return _names_model(data)


def _models_view(
    home: Path,
    config: dict[str, Any] | None,
    memory: StartMemory,
    chosen: bool,
) -> dict[str, Any]:
    try:
        answered_before = bool(steps_module._models_answered(memory, home))
    except Exception:
        answered_before = False
    if config is None:
        return {
            "roles": [],
            "chosen": bool(chosen),
            "answered_before": answered_before,
        }
    llm = config.get("llm") if isinstance(config, dict) else None
    raw_default = (
        config.get("model") or config.get("default_model")
        if isinstance(config, dict)
        else None
    )
    default_model = (
        raw_default.strip()
        if isinstance(raw_default, str) and raw_default.strip()
        else None
    )
    roles: list[dict[str, Any]] = []
    for role in _ROLE_ORDER:
        try:
            model = _section_model(llm, role, default_model)
        except Exception:
            model = default_model
        roles.append(
            {
                "role": role,
                "label": _label(role),
                "model": model,
            }
        )
    return {
        "roles": roles,
        "chosen": bool(chosen),
        "answered_before": answered_before,
    }


def _starters_view() -> list[dict[str, str]]:
    try:
        starters = list_starters()
        home = Path.home()
    except Exception:
        return []
    rows: list[dict[str, str]] = []
    for starter in starters:
        try:
            rows.append(
                {
                    "id": str(starter.id),
                    "summary": str(starter.summary),
                    "folder": str(home / str(starter.id)),
                }
            )
        except Exception:
            continue
    return rows


def _project_view(
    memory: StartMemory,
) -> tuple[dict[str, Any] | None, Path | None]:
    if not memory.project:
        return None, None
    try:
        path = Path(str(memory.project)).expanduser()
    except Exception:
        return None, None
    checks: list[dict[str, Any]] = []
    try:
        for check in check_folder(path):
            checks.append(
                {
                    "sentence": str(check.sentence),
                    "ok": bool(check.ok),
                    "commands": [
                        str(item)
                        for item in (check.commands or ())
                        if str(item)
                    ],
                }
            )
    except Exception:
        checks = []
    return (
        {
            "path": str(path),
            "starter": memory.starter,
            "checks": checks,
        },
        path,
    )


def _house_rules_done(
    steps: list[dict[str, Any]],
    memory: StartMemory,
) -> bool:
    for row in steps:
        if row.get("id") == "house_rules":
            return bool(row.get("done"))
    try:
        return bool(steps_module._house_rules_step(memory).done)
    except Exception:
        return False


def _rules_view(
    project: Path | None,
    home: Path,
    set_up: bool,
) -> dict[str, Any] | None:
    if project is None:
        return None
    try:
        rules = project_step.describe_house_rules(project, home=home)
        return {
            "test_command": rules.test_command,
            "test_command_editable": bool(rules.test_command_editable),
            "trust_warning": str(rules.trust_warning or ""),
            "set_up": bool(set_up),
        }
    except Exception:
        return {
            "test_command": None,
            "test_command_editable": False,
            "trust_warning": "",
            "set_up": bool(set_up),
        }


def _agent_unreadable(agent: Any, targets: dict[str, Any]) -> bool:
    try:
        config_path = Path(getattr(agent, "config_path"))
    except Exception:
        return False
    try:
        if not config_path.exists():
            return False
    except Exception:
        return False
    target = targets.get(str(getattr(agent, "name", "") or ""))
    if target is None:
        try:
            target = next(
                item
                for item in targets.values()
                if Path(item.config_path) == config_path
            )
        except Exception:
            target = None
    if target is not None:
        try:
            from snodo.mcp import installer

            installer._read_target(target)
            return False
        except Exception:
            return True
    try:
        text = config_path.read_text(encoding="utf-8")
    except Exception:
        return True
    if not text.strip():
        return False
    try:
        if config_path.suffix == ".toml":
            import tomlkit

            tomlkit.parse(text)
        else:
            import json

            json.loads(text)
    except Exception:
        return True
    return False


def _agents_view(project: Path | None) -> list[dict[str, Any]]:
    if project is None:
        return []
    try:
        agents = list(agent_step.find_agents(project) or [])
    except Exception:
        return []
    targets: dict[str, Any] = {}
    try:
        from snodo.mcp import installer

        targets = {str(item.name): item for item in installer.client_targets()}
    except Exception:
        targets = {}
    rows: list[dict[str, Any]] = []
    for agent in agents:
        try:
            name = str(getattr(agent, "name", "") or "")
            if _agent_unreadable(agent, targets):
                state = "unreadable"
            elif bool(getattr(agent, "has_entry", False)):
                state = "connected"
            else:
                state = "new"
            command = getattr(agent, "start_command", None)
            rows.append(
                {
                    "name": name,
                    "state": state,
                    "start_command": str(command) if command else None,
                }
            )
        except Exception:
            continue
    return rows


def _texts_view(project: Path | None, home: Path) -> dict[str, Any] | None:
    if project is None:
        return None
    first: str | None = None
    second: str | None = None
    try:
        text = agent_step.agent_text(project, home=home)
        if text is not None:
            first = str(text)
    except Exception:
        first = None
    try:
        text = agent_step.second_agent_text(project, home=home)
        if text is not None:
            second = str(text)
    except Exception:
        second = None
    if first is None and second is None:
        return None
    return {"first": first, "second": second}


def _cloud_view(
    memory: StartMemory,
    config: dict[str, Any] | None,
) -> dict[str, bool]:
    on = False
    if isinstance(config, dict):
        cloud = config.get("cloud")
        if isinstance(cloud, dict) and cloud.get("sync_enabled") is True:
            on = True
    return {
        "on": on,
        "declined": bool(getattr(memory, "cloud_offer_declined", False)),
    }


def build_start_view(home: str | Path | None = None) -> dict[str, Any]:
    """Return everything the getting-started page shows, read from disk."""
    directory = resolve_home() if home is None else Path(home).expanduser()
    try:
        memory = load_start(directory)
    except Exception:
        memory = StartMemory()
    manager = ConfigManager(config_dir=directory)
    config = _load_config(manager)
    chosen = _config_chosen(manager, config)
    steps, current = _steps_view(directory)
    access = _access_view(directory, manager, config, _signed_in(directory))
    models = _models_view(directory, config, memory, chosen)
    starters = _starters_view()
    project, project_path = _project_view(memory)
    rules = _rules_view(
        project_path,
        directory,
        _house_rules_done(steps, memory),
    )
    agents = _agents_view(project_path)
    texts = _texts_view(project_path, directory)
    cloud = _cloud_view(memory, config)
    return {
        "steps": steps,
        "current": current,
        "access": access,
        "models": models,
        "starters": starters,
        "project": project,
        "rules": rules,
        "agents": agents,
        "texts": texts,
        "cloud": cloud,
    }
