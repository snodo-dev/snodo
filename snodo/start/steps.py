"""Read which getting-started steps are done and what is missing next.

Everything here is read from what is really on disk: sign-in state, the user
config and its keys, the chosen project, its protocol, the agents' configs,
the project's jobs and tasks, and the small ``start.json`` memory. Reading
makes no model call, no network call and never refreshes a sign-in. No key,
token, name or email is returned.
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
    "get_steps",
    "next_step",
    "read_steps",
]

STEP_TITLES = (
    ("model_access", "Model access"),
    ("models", "Models"),
    ("project", "Project"),
    ("house_rules", "House rules"),
    ("your_agent", "Your agent"),
    ("watch", "Watch it work"),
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


def _invalid_config_sentence(findings: list[dict[str, Any]]) -> str:
    first = findings[0] if findings else {}
    key = (
        first.get("path")
        or first.get("key")
        or first.get("section")
        or "$"
    )
    message = first.get("message") or "Invalid value."
    hint = first.get("hint") or ""
    sentence = f"The config is not valid. {key}: {message}"
    if hint:
        sentence = f"{sentence} Hint: {hint}"
    more = len(findings) - 1
    if more == 1:
        sentence = f"{sentence} There is 1 more finding."
    elif more > 1:
        sentence = f"{sentence} There are {more} more findings."
    return sentence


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


def _provider_is_local_without_key(provider: str, pc: Any) -> bool:
    """Whether this provider points at its own server and sets no key."""
    if provider == "snodo-cloud" or pc is None:
        return False
    if str(getattr(pc, "auth", "") or "").strip():
        return False
    if not str(getattr(pc, "base_url", "") or "").strip():
        return False
    return not any(
        str(getattr(pc, field, "") or "").strip()
        for field in ("api_key", "api_key_env", "api_key_ref")
    )


def _subprocess_coder_model(model: str) -> bool:
    """Whether snodo runs *model* through a coder that has its own login."""
    if "/" not in model:
        return False
    try:
        from snodo.cli.commands.models_check import _subprocess_coder_for_model

        return _subprocess_coder_for_model(model) is not None
    except Exception:
        return False


def _model_provider(model: str, providers: dict[str, Any]) -> str | None:
    try:
        provider = ConfigManager.provider_for_model(model)
    except Exception:
        provider = None
    if not provider and "/" in model:
        candidate = model.split("/", 1)[0]
        if candidate in providers:
            provider = candidate
    return provider


def _model_keyless_kind(model: str, providers: dict[str, Any]) -> str | None:
    """Return how *model* gets access without a key, or None when it needs one."""
    if "/" in model:
        prefix = model.split("/", 1)[0]
        if prefix in providers and _provider_is_local_without_key(
            prefix, providers.get(prefix)
        ):
            return "local"
    if _subprocess_coder_model(model):
        return "login"
    provider = _model_provider(model, providers)
    if provider and _provider_is_local_without_key(provider, providers.get(provider)):
        return "local"
    return None


def _keyless_model_access_fact(
    coder_model: str | None,
    validator_model: str | None,
    providers: dict[str, Any],
) -> str:
    found: list[tuple[str, str]] = []
    for role, model in (("coder", coder_model), ("validator", validator_model)):
        if not model:
            continue
        kind = _model_keyless_kind(model, providers)
        if kind:
            found.append((role, kind))
    if not found:
        return ""
    if any(role == "coder" and kind == "login" for role, kind in found):
        return "Your coder signs in by itself."
    if any(kind == "local" for _, kind in found):
        return "A model on your own server is set up."
    return f"Your {found[0][0]} signs in by itself."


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
    provider = _model_provider(model, providers)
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


def _config_names_cloud_model(
    config: Any,
    coder_model: str | None,
    validator_model: str | None,
    providers: dict[str, Any],
) -> bool:
    """Whether the config names a model served by the snodo-cloud provider."""
    candidates: list[Any] = [coder_model, validator_model]
    if isinstance(config, dict):
        candidates.extend([config.get("model"), config.get("default_model")])
        llm = config.get("llm")
        if isinstance(llm, dict):
            for section in llm.values():
                if not isinstance(section, dict):
                    continue
                candidates.append(section.get("model"))
                models = section.get("models")
                if isinstance(models, list):
                    for item in models:
                        if isinstance(item, str):
                            candidates.append(item)
                        elif isinstance(item, dict):
                            candidates.append(item.get("model"))
    for candidate in candidates:
        if not isinstance(candidate, str) or not candidate.strip():
            continue
        model = candidate.strip()
        if _model_provider(model, providers) == "snodo-cloud":
            return True
        if model.startswith("snodo-cloud/"):
            return True
    return False


def _oauth_label(signed_in: bool, config: Any, providers: list[str]) -> str:
    if signed_in:
        return "Signed in to snodo cloud."
    if _cloud_api_key(config):
        return "Snodo cloud key is configured."
    if providers:
        return f"Key found for {providers[0]}."
    return ""


def _models_answered(memory: StartMemory, home: Path | None) -> bool:
    if not memory.models_checked_at or not memory.models_fingerprint:
        return False
    return memory.models_fingerprint == config_fingerprint(home)


def _model_access_step(
    config: Any,
    manager: ConfigManager,
    home: Path | None,
    memory: StartMemory,
    signed_in: bool,
) -> Step:
    cloud_key = _cloud_api_key(config)
    coder_model, validator_model = _config_models(config, manager)
    try:
        all_providers = manager.get_providers()
    except Exception:
        all_providers = {}
    cloud_model_named = _config_names_cloud_model(
        config, coder_model, validator_model, all_providers
    )
    cloud_sign_in = signed_in and cloud_model_named
    providers = _providers_available(manager, config, cloud_sign_in)
    if signed_in and not cloud_model_named:
        providers = [name for name in providers if name != "snodo-cloud"]
    keyless_fact = _keyless_model_access_fact(coder_model, validator_model, all_providers)
    answered = _models_answered(memory, home)
    done = cloud_sign_in or cloud_key or bool(providers) or bool(keyless_fact) or answered
    if done:
        if cloud_sign_in or cloud_key:
            fact = _oauth_label(signed_in, config, providers)
        elif keyless_fact:
            fact = keyless_fact
        elif providers:
            fact = _oauth_label(False, config, providers)
        else:
            fact = "The models have answered a check."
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
    config_invalid = False

    findings = validate_config(manager)
    if findings:
        config_invalid = True
        missing.append(_invalid_config_sentence(findings))
        commands.append("snodo config validate")
    try:
        manager.load()
    except ConfigError:
        if not config_invalid:
            missing.append("The config is not valid.")
            commands.append("snodo config validate")
    except Exception:
        if not config_invalid:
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
    models_answered = _models_answered(memory, home)
    seen_models: set[str] = set()
    key_problem = False
    for role, model in required:
        if model in seen_models:
            continue
        seen_models.add(model)
        if models_answered:
            continue
        present, provider = _model_key_present(model, manager, signed_in, providers)
        if present:
            continue
        if _model_keyless_kind(model, providers):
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

    if not memory.models_checked_at:
        missing.append("The models have not answered a check yet.")
        commands.append("snodo models --check")
        commands.extend(
            f"snodo config set {setting} <model>"
            for setting in (
                "llm.coder.model",
                "llm.validator.model",
                "llm.classifier.model",
            )
        )
    elif not models_answered:
        missing.append("The config changed since the models last answered.")
        commands.append("snodo models --check")
        commands.extend(
            f"snodo config set {setting} <model>"
            for setting in (
                "llm.coder.model",
                "llm.validator.model",
                "llm.classifier.model",
            )
        )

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


def _your_agent_step(memory: StartMemory) -> Step:
    if not memory.project:
        return Step(
            "your_agent",
            "Your agent",
            False,
            "",
            ("Choose a project first.",),
            ("snodo start",),
        )
    path = _folder(memory.project)
    try:
        from snodo.start import agent_step

        agents = list(agent_step.find_agents(path) or [])
    except Exception:
        agents = []
    names = [str(agent.name) for agent in agents if getattr(agent, "has_entry", False)]
    if names:
        fact = "Connected: " + ", ".join(names)
        return Step("your_agent", "Your agent", True, fact)
    if not agents:
        return Step(
            "your_agent",
            "Your agent",
            False,
            "",
            ("No agent was found on this computer.",),
            ("snodo install",),
        )
    return Step(
        "your_agent",
        "Your agent",
        False,
        "",
        ("No agent has an entry for this project yet.",),
        ("snodo start",),
    )


def _has_job_or_task(path: Path) -> bool:
    for folder in ("jobs", "tasks"):
        directory = path / ".snodo" / folder
        try:
            if directory.is_dir() and any(directory.iterdir()):
                return True
        except OSError:
            continue
    return False


def _watch_step(memory: StartMemory) -> Step:
    if not memory.project:
        return Step(
            "watch",
            "Watch it work",
            False,
            "",
            ("Choose a project first.",),
            ("snodo start",),
        )
    path = _folder(memory.project)
    if not path.exists() or not path.is_dir():
        return Step(
            "watch",
            "Watch it work",
            False,
            str(path),
            ("The project folder does not exist.",),
            ("snodo start",),
        )
    if _has_job_or_task(path):
        return Step(
            "watch",
            "Watch it work",
            True,
            "The project has a job or a task.",
        )
    return Step(
        "watch",
        "Watch it work",
        False,
        "",
        ("No job or task has been run in this project yet.",),
        ("snodo start",),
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
        _model_access_step(config, manager, directory, memory, signed_in),
        _models_step(config, manager, directory, memory, signed_in),
        _project_step(memory),
        _house_rules_step(memory),
        _your_agent_step(memory),
        _watch_step(memory),
    ]
    return steps


# Kept for callers that still use the former name.
get_steps = read_steps


def next_step(
    steps: list[Step] | None = None,
    home: str | Path | None = None,
) -> Step | None:
    """Return the first step that is not done, or None when all are done."""
    current = read_steps(home) if steps is None else steps
    return next((step for step in current if not step.done), None)
