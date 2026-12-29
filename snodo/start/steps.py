"""Read which getting-started steps are done and what is missing next.

Everything here is read from what is really on disk: sign-in state, the user
config and its keys, the chosen project, its protocol, the first job's state
and the small ``start.json`` memory. Reading makes no model call, no network
call and never refreshes a sign-in. No key, token, name or email is returned.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from snodo.config import ConfigError, ConfigManager
from snodo.config_pull import missing_keys
from snodo.config_validation import validate_config
from snodo.paths import resolve_home
from snodo.start.memory import (
    StartMemory,
    config_fingerprint,
    load_start,
    protocol_fingerprint,
)
from snodo.start.project_checks import check_folder

__all__ = [
    "STEP_TITLES",
    "Step",
    "get_next_step",
    "get_steps",
    "next_step",
    "read_steps",
    "where_am_i",
]

STEP_TITLES = (
    ("model_access", "Model access"),
    ("models", "Models"),
    ("project", "Project"),
    ("house_rules", "House rules"),
    ("first_task", "First task"),
    ("what_happened", "What happened"),
)


@dataclass(frozen=True)
class Step:
    """One getting-started step with its plain fact and what is missing."""

    id: str
    title: str
    done: bool
    fact: str = ""
    missing: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()


def _home(home: str | Path | None = None) -> Path:
    return resolve_home() if home is None else Path(home).expanduser()


def _oauth_state(home: str | Path | None = None) -> Any:
    """Read cloud OAuth state without refreshing it or calling the network."""
    try:
        if home is None:
            from snodo.infrastructure.cloud_oauth_store import load_oauth_state

            return load_oauth_state()
        path = _home(home) / "cloud_oauth.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None
        from types import SimpleNamespace

        return SimpleNamespace(
            client_id=raw.get("client_id"),
            access_token=raw.get("access_token"),
            refresh_token=raw.get("refresh_token"),
            expires_at=raw.get("expires_at"),
        )
    except Exception:
        return None


def _signed_in_cloud(state: Any) -> bool:
    if state is None:
        return False
    if getattr(state, "refresh_token", None):
        return True
    if not getattr(state, "access_token", None):
        return False
    expires_at = getattr(state, "expires_at", None)
    if expires_at is None or isinstance(expires_at, bool):
        return True
    try:
        return time.time() < float(expires_at)
    except (TypeError, ValueError):
        return True


def _cloud_api_key(config: Any) -> bool:
    if not isinstance(config, dict):
        return False
    cloud = config.get("cloud")
    if not isinstance(cloud, dict):
        return False
    key = cloud.get("api_key")
    return isinstance(key, str) and bool(key.strip())


def _provider_has_key(provider: str, pc: Any, signed_in: bool) -> bool:
    if pc is None:
        return False
    auth = getattr(pc, "auth", "") or ""
    if auth == "chatgpt-oauth":
        try:
            from snodo.infrastructure.chatgpt_oauth import chatgpt_sign_in_state

            return chatgpt_sign_in_state() is not None
        except Exception:
            return False
    api_key = getattr(pc, "api_key", "") or ""
    if api_key:
        if api_key.startswith("@keys/"):
            name = api_key.removeprefix("@keys/").removesuffix(".key")
            try:
                from snodo.provider_key_files import provider_file

                return provider_file(name).exists()
            except Exception:
                return False
        return True
    reference = getattr(pc, "api_key_ref", "") or ""
    if reference:
        if reference.startswith("env:"):
            return bool(os.environ.get(reference[4:].strip()))
        if reference.startswith("command:"):
            # Never run a command while only reading the steps.
            return True
        return bool(reference.strip())
    env_name = getattr(pc, "api_key_env", "") or ""
    if env_name:
        return bool(os.environ.get(env_name))
    return provider == "snodo-cloud" and signed_in


def _providers_available(manager: ConfigManager, config: Any, signed_in: bool) -> list[str]:
    try:
        providers = manager.get_providers()
    except Exception:
        return []
    names: list[str] = []
    for name, pc in providers.items():
        if name == "snodo-cloud":
            if signed_in or _cloud_api_key(config) or _provider_has_key(name, pc, signed_in):
                names.append(name)
            continue
        if _provider_has_key(name, pc, signed_in):
            names.append(name)
    return sorted(names)


def _model_key_present(
    model: str,
    manager: ConfigManager,
    signed_in: bool,
    providers: dict[str, Any],
) -> tuple[bool, str | None]:
    try:
        provider = ConfigManager.provider_for_model(model)
    except Exception:
        provider = None
    if not provider and "/" in model:
        candidate = model.split("/", 1)[0]
        if candidate in providers:
            provider = candidate
    if not provider:
        return False, None
    if provider == "snodo-cloud":
        if signed_in:
            return True, provider
        try:
            config = manager.load()
        except Exception:
            config = {}
        if _cloud_api_key(config):
            return True, provider
    return _provider_has_key(provider, providers.get(provider), signed_in), provider


def _oauth_label(signed_in: bool, config: Any, providers: list[str]) -> str:
    if signed_in:
        return "Signed in to snodo cloud."
    if _cloud_api_key(config):
        return "Snodo cloud key is configured."
    if providers:
        return f"Key found for {providers[0]}."
    return ""


def _model_access_step(config: Any, manager: ConfigManager, home: Path | None, signed_in: bool) -> Step:
    providers = _providers_available(manager, config, signed_in)
    cloud_key = _cloud_api_key(config)
    done = signed_in or cloud_key or bool(providers)
    fact = _oauth_label(signed_in, config, providers) if done else ""
    if done:
        return Step("model_access", "Model access", True, fact)
    return Step(
        "model_access",
        "Model access",
        False,
        "",
        ("No model access is set up yet.",),
        ("snodo config add <provider> <key>", "snodo cloud login"),
    )


def _config_models(config: Any, manager: ConfigManager) -> tuple[str | None, str | None]:
    try:
        default_model = manager.get_model()
    except Exception:
        default_model = config.get("model") if isinstance(config, dict) else None
    coder: str | None = None
    try:
        coder = manager.get_coder_model()
    except Exception:
        coder = default_model if isinstance(default_model, str) else None
    validator: str | None = None
    llm = config.get("llm") if isinstance(config, dict) else None
    if isinstance(llm, dict):
        for section_name in ("validator", "validator_llm"):
            section = llm.get(section_name)
            if isinstance(section, dict):
                value = section.get("model")
                if isinstance(value, str) and value.strip():
                    validator = value
                    break
    if validator is None and isinstance(default_model, str) and default_model.strip():
        validator = default_model
    return (
        coder if isinstance(coder, str) and coder.strip() else None,
        validator,
    )


def _models_step(
    config: Any,
    manager: ConfigManager,
    home: Path | None,
    memory: StartMemory,
    signed_in: bool,
) -> Step:
    missing: list[str] = []
    commands: list[str] = []

    findings = validate_config(manager)
    if findings:
        missing.append("The config is not valid.")
        commands.append("snodo config validate")
    try:
        manager.load()
    except ConfigError:
        if "The config is not valid." not in missing:
            missing.append("The config is not valid.")
            commands.append("snodo config validate")
    except Exception:
        if "The config is not valid." not in missing:
            missing.append("The config could not be read.")
            commands.append("snodo config validate")

    coder_model, validator_model = _config_models(config, manager)
    if not coder_model:
        missing.append("No model is named for the coder.")
        commands.append("snodo config set llm.coder.model <model>")
    if not validator_model:
        missing.append("No model is named for the validators.")
        commands.append("snodo config set llm.validator.model <model>")

    try:
        providers = manager.get_providers()
    except Exception:
        providers = {}
    try:
        missing_sources = set(missing_keys(config))
    except Exception:
        missing_sources = set()

    required: list[tuple[str, str]] = []
    if coder_model:
        required.append(("coder", coder_model))
    if validator_model:
        required.append(("validator", validator_model))
    seen_models: set[str] = set()
    key_problem = False
    for role, model in required:
        if model in seen_models:
            continue
        seen_models.add(model)
        present, provider = _model_key_present(model, manager, signed_in, providers)
        if present:
            continue
        key_problem = True
        label = provider or model
        sentence = f"The key for the {role} model ({label}) is missing."
        if provider and provider != "snodo-cloud":
            pc = providers.get(provider)
            env_name = getattr(pc, "api_key_env", "") if pc is not None else ""
            if env_name and env_name in missing_sources:
                sentence = (
                    f"The key for the {role} model ({provider}) is missing; "
                    f"set {env_name}."
                )
        missing.append(sentence)
        if provider == "snodo-cloud":
            commands.append("snodo cloud login")
        elif provider:
            commands.append(f"snodo config add {provider} <key>")
        else:
            commands.append("snodo models --check")

    fingerprint_matches = bool(
        memory.models_checked_at
        and memory.models_fingerprint
        and memory.models_fingerprint == config_fingerprint(home)
    )
    if not memory.models_checked_at:
        missing.append("The models have not answered a check yet.")
        commands.append("snodo models --check")
    elif not fingerprint_matches:
        missing.append("The config changed since the models last answered.")
        commands.append("snodo models --check")

    done = not missing and bool(coder_model and validator_model) and not key_problem
    fact = ""
    if done:
        fact = f"writes the code: {coder_model}; checks the work: {validator_model}"
    return Step("models", "Models", done, fact, tuple(missing), tuple(dict.fromkeys(commands)))


def _folder(path_value: str) -> Path:
    return Path(path_value).expanduser()


def _project_step(memory: StartMemory) -> Step:
    if not memory.project:
        return Step(
            "project",
            "Project",
            False,
            "",
            ("No project is chosen yet.",),
            ("snodo start",),
        )
    path = _folder(memory.project)
    fact = str(path)
    if not path.exists() or not path.is_dir():
        return Step(
            "project",
            "Project",
            False,
            fact,
            ("The project folder does not exist.",),
            ("snodo start",),
        )
    checks = check_folder(path)
    failed = [check for check in checks if not check.ok]
    if not failed:
        return Step("project", "Project", True, fact)
    sentences: list[str] = []
    commands: list[str] = []
    for check in failed:
        if check.sentence not in sentences:
            sentences.append(check.sentence)
        commands.extend(check.commands)
    return Step(
        "project",
        "Project",
        False,
        fact,
        tuple(sentences),
        tuple(dict.fromkeys(commands)),
    )


def _readable_protocol(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
        data = yaml.safe_load(text)
    except (OSError, UnicodeError, yaml.YAMLError, ValueError):
        return False
    return isinstance(data, dict)


def _set_up_locally(path: Path) -> bool:
    snodo_dir = path / ".snodo"
    return (snodo_dir / "state.json").is_file() or (snodo_dir / "project.json").is_file()


def _trust_remembered_for(memory: StartMemory, path: Path) -> bool:
    if not memory.trusted_project or not memory.trusted_fingerprint:
        return False
    try:
        remembered = Path(memory.trusted_project).expanduser().resolve()
        current = path.resolve()
    except (OSError, RuntimeError):
        remembered = Path(memory.trusted_project).expanduser()
        current = path
    if remembered != current:
        return False
    return memory.trusted_fingerprint == protocol_fingerprint(path)


def _house_rules_step(memory: StartMemory) -> Step:
    if not memory.project:
        return Step(
            "house_rules",
            "House rules",
            False,
            "",
            ("Choose a project first.",),
            ("snodo start",),
        )
    path = _folder(memory.project)
    protocol = path / ".snodo" / "protocol.yml"
    readable = _readable_protocol(protocol)
    set_up = _set_up_locally(path)
    trusted = readable and _trust_remembered_for(memory, path)
    if readable and (set_up or trusted):
        return Step("house_rules", "House rules", True, str(protocol))
    missing: list[str] = []
    commands: list[str] = []
    if not readable:
        missing.append("The project has no readable .snodo/protocol.yml.")
        commands.append("snodo init")
    elif not set_up and not trusted:
        missing.append(
            "This project brings its own house rules, and the trust question is still open."
        )
        commands.append("snodo start")
    return Step(
        "house_rules",
        "House rules",
        False,
        str(protocol) if readable else "",
        tuple(missing),
        tuple(dict.fromkeys(commands)),
    )


def _safe_job_id(job_id: str) -> bool:
    return bool(job_id) and "/" not in job_id and "\\" not in job_id and job_id not in (".", "..")


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _terminal_statuses() -> set[str]:
    try:
        from snodo.jobs import TERMINAL_STATUSES

        return set(TERMINAL_STATUSES)
    except Exception:
        return {"completed", "failed", "cancelled", "unmerged"}


def _job_state(memory: StartMemory) -> tuple[Path, dict[str, Any] | None]:
    if not memory.project or not memory.job or not _safe_job_id(memory.job):
        return Path(), None
    path = _folder(memory.project) / ".snodo" / "jobs" / memory.job / "state.json"
    return path, _read_json(path)


def _job_ended(state: dict[str, Any] | None) -> bool:
    if not isinstance(state, dict):
        return False
    status = state.get("status")
    if status in _terminal_statuses():
        return True
    return (
        state.get("completed_at") is not None
        and status not in ("queued", "running", None)
    )


def _first_task_step(memory: StartMemory) -> Step:
    if not memory.project:
        return Step(
            "first_task",
            "First task",
            False,
            "",
            ("Choose a project first.",),
            ("snodo start",),
        )
    if not memory.job:
        return Step(
            "first_task",
            "First task",
            False,
            "",
            ("The first task has not been started yet.",),
            ("snodo start",),
        )
    if not _safe_job_id(memory.job):
        return Step(
            "first_task",
            "First task",
            False,
            "",
            ("The first task's job id is not valid.",),
            ("snodo start",),
        )
    state_path, state = _job_state(memory)
    if state is None:
        return Step(
            "first_task",
            "First task",
            False,
            memory.job,
            ("The remembered first task job was not found in this project.",),
            ("snodo start",),
        )
    if not _job_ended(state):
        return Step(
            "first_task",
            "First task",
            False,
            f"{memory.job} is still running.",
            ("The first task has not ended yet.",),
        )
    return Step("first_task", "First task", True, f"{memory.job} has ended.")


def _what_happened_step(memory: StartMemory) -> Step:
    if not memory.project:
        return Step(
            "what_happened",
            "What happened",
            False,
            "",
            ("Choose a project first.",),
            ("snodo start",),
        )
    if not memory.job:
        return Step(
            "what_happened",
            "What happened",
            False,
            "",
            ("There is no first task outcome yet.",),
            ("snodo start",),
        )
    if not _safe_job_id(memory.job):
        return Step(
            "what_happened",
            "What happened",
            False,
            "",
            ("The first task's job id is not valid.",),
            ("snodo start",),
        )
    state_path, state = _job_state(memory)
    if state is None:
        return Step(
            "what_happened",
            "What happened",
            False,
            "",
            ("The first task outcome could not be read.",),
            ("snodo start",),
        )
    if not _job_ended(state):
        return Step(
            "what_happened",
            "What happened",
            False,
            "",
            ("The first task has not ended yet.",),
        )
    return Step(
        "what_happened",
        "What happened",
        True,
        "The outcome of the first task is ready.",
    )


def read_steps(home: str | Path | None = None) -> list[Step]:
    """Return the six getting-started steps in order."""
    directory = _home(home)
    memory = load_start(directory)
    manager = ConfigManager(config_dir=directory)
    try:
        config = manager.load()
    except Exception:
        config = {}
    oauth = _oauth_state(home)
    signed_in = _signed_in_cloud(oauth)
    steps = [
        _model_access_step(config, manager, directory, signed_in),
        _models_step(config, manager, directory, memory, signed_in),
        _project_step(memory),
        _house_rules_step(memory),
        _first_task_step(memory),
        _what_happened_step(memory),
    ]
    return steps


get_steps = read_steps
where_am_i = read_steps


def next_step(
    steps: list[Step] | None = None,
    home: str | Path | None = None,
) -> Step | None:
    """Return the first step that is not done, or None when all are done."""
    current = read_steps(home) if steps is None else steps
    return next((step for step in current if not step.done), None)


get_next_step = next_step
