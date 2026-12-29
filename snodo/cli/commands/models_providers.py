"""Provider credential availability and listing for ``snodo models``."""

import logging
import os
import re

_logger = logging.getLogger(__name__)


def _reference_configured(reference: str) -> bool:
    """Whether a key reference counts as configured without resolving it."""
    from snodo.config import ConfigError, ConfigManager

    try:
        scheme, target = ConfigManager._parse_key_reference(reference)
    except ConfigError:
        return False
    if scheme == "command":
        return True
    return bool(os.environ.get(target))


def _configured_provider_names(providers: dict) -> list[str]:
    """Return configured providers whose credentials are available."""
    from snodo.config import ConfigManager

    manager = ConfigManager()

    def configured(name, pc) -> bool:
        if manager.provider_uses_oauth(name):
            return True
        if name == "snodo-cloud":
            return manager.provider_key_available(name)
        api_key = getattr(pc, "api_key", "")
        api_key_env = getattr(pc, "api_key_env", "")
        api_key_ref = getattr(pc, "api_key_ref", "")
        return bool(
            api_key
            or (api_key_env and os.environ.get(api_key_env))
            or (api_key_ref and _reference_configured(api_key_ref))
        )

    return sorted(name for name, pc in providers.items() if configured(name, pc))


def _list_providers(providers: dict) -> int:
    """Print configured providers and the recovery hint for cloud login."""
    from snodo.config import ConfigManager

    configured = _configured_provider_names(providers)
    if not configured:
        print("No providers configured. Add a key with: snodo config add <provider> <key>")
        print("  Then run: snodo models --provider=<name>")
        if "snodo-cloud" in providers:
            print("  snodo-cloud    unavailable — run: snodo cloud login")
        print("  Or run: snodo models --provider-list to see each provider and its roles")
        return 0
    print("Configured providers:\n")
    for name in configured:
        if ConfigManager().provider_uses_oauth(name):
            from snodo.infrastructure.chatgpt_oauth import chatgpt_sign_in_state

            if chatgpt_sign_in_state() is not None:
                status = "signed in"
            else:
                status = f"not signed in — run: snodo models --provider {name} --authenticate"
            print(f"  {name:<14} {status}")
        else:
            print(f"  {name:<14} configured")
    if "snodo-cloud" in providers and "snodo-cloud" not in configured:
        print("  snodo-cloud    unavailable — run: snodo cloud login")
    print(
        "\nRun: snodo models --provider-list to see each provider and its roles, "
        "or snodo models --provider=<name> to list models"
    )
    return 0


def _configured_models() -> list[tuple[str, str]]:
    """Return the distinct models named by the project's LLM role config."""
    from snodo.config import ConfigManager

    config = ConfigManager().load()
    llm = config.get("llm", {})
    if not isinstance(llm, dict):
        llm = {}
    default_model = config.get("model") or ConfigManager().get_model()

    configured: list[tuple[str, str]] = []
    role_models = [
        ("coder", llm.get("coder", {})),
        ("validator", llm.get("validator") or llm.get("validator_llm") or {}),
        ("classifier", llm.get("classifier", {})),
    ]
    for role, section in role_models:
        model = section.get("model") if isinstance(section, dict) else None
        configured.append((role, model or default_model))
    recon = llm.get("recon", {})
    from snodo.infrastructure.config import ReconConfig

    recon_models = ReconConfig.model_validate(
        recon if isinstance(recon, dict) else {}
    ).model_names()
    if recon_models:
        configured.extend(("recon", model) for model in recon_models if model)
    else:
        configured.append(("recon", default_model))

    seen = set()
    return [
        (role, model)
        for role, model in configured
        if model and not ((role, model) in seen or seen.add((role, model)))
    ]


def _provider_is_local_without_key(provider: str, pc) -> bool:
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


def _provider_of_model(model: str, providers: dict) -> str | None:
    """Resolve a configured role model to a provider block name."""
    if "/" in model:
        for segment in model.split("/"):
            if segment in providers:
                return segment
    try:
        from snodo.config import ConfigManager

        provider = ConfigManager.provider_for_model(model)
    except Exception:
        provider = None
    return provider if provider in providers else None


def _roles_by_provider(providers: dict) -> dict[str, list[str]]:
    """Map each provider to the configured LLM roles that use it."""
    roles: dict[str, list[str]] = {name: [] for name in providers}
    try:
        configured = _configured_models()
    except Exception:
        configured = []
    for role, model in configured:
        provider = _provider_of_model(model, providers)
        if provider is not None and role not in roles[provider]:
            roles[provider].append(role)
    return roles


def _written_provider_names(manager) -> set[str]:
    """Return provider names explicitly written in the config file."""
    try:
        config = manager.load()
    except Exception:
        return set()
    raw = config.get("providers", {}) if isinstance(config, dict) else {}
    if not isinstance(raw, dict):
        return set()
    return {name for name in raw if isinstance(name, str)}


def _encrypted_key_file_exists(provider: str, reference: str) -> bool:
    """Check for a local encrypted key file without decrypting or reading it."""
    name = reference.removeprefix("@keys/").removesuffix(".key")
    if reference != f"@keys/{name}.key" or name != provider:
        return False
    try:
        from snodo.provider_key_files import provider_file

        return provider_file(name).exists()
    except Exception:
        return False


def _parse_reference(reference: str) -> tuple[str, str] | None:
    """Parse a credential reference, returning None when it is invalid."""
    try:
        from snodo.config import ConfigError, ConfigManager

        return ConfigManager._parse_key_reference(reference)
    except (ConfigError, AttributeError, TypeError, ValueError):
        return None


def _sign_in_available() -> bool:
    """Read stored ChatGPT sign-in state without refreshing or calling out."""
    try:
        from snodo.infrastructure.chatgpt_oauth import chatgpt_sign_in_state

        return chatgpt_sign_in_state() is not None
    except Exception:
        return False


def _cloud_credential_source(manager) -> tuple[str, str | None, bool]:
    """Report the cloud model credential source without network calls."""
    try:
        from snodo.infrastructure.cloud_oauth_store import load_oauth_state

        state = load_oauth_state()
        if state.client_id and (state.access_token or state.refresh_token):
            return "sign_in", None, True
    except Exception as exc:
        _logger.debug("Could not read cloud OAuth state: %s", exc)
    try:
        config = manager.load()
        cloud = config.get("cloud", {}) if isinstance(config, dict) else {}
        key = cloud.get("api_key") if isinstance(cloud, dict) else ""
        if isinstance(key, str) and key.strip():
            return "config_file", None, True
    except Exception as exc:
        _logger.debug("Could not read cloud credential config: %s", exc)
    return "no_key", None, False


def _key_source_info(provider: str, pc, manager) -> tuple[str, str | None, bool]:
    """Return (source, env_var, key_available) without showing or running a key."""
    auth = str(getattr(pc, "auth", "") or "").strip()
    oauth = auth == "chatgpt-oauth"
    if not oauth:
        try:
            oauth = bool(manager.provider_uses_oauth(provider))
        except Exception:
            oauth = False
    if oauth:
        return "sign_in", None, _sign_in_available()
    if provider == "snodo-cloud":
        return _cloud_credential_source(manager)

    api_key = getattr(pc, "api_key", "") or ""
    if api_key:
        if api_key.startswith("@keys/"):
            if _encrypted_key_file_exists(provider, api_key):
                return "encrypted_key_file", None, True
            return "no_key", None, False
        return "config_file", None, True

    reference = getattr(pc, "api_key_ref", "") or ""
    if reference:
        parsed = _parse_reference(reference)
        if parsed is None:
            return "no_key", None, False
        scheme, target = parsed
        if scheme == "env":
            if os.environ.get(target):
                return "env", target, True
            return "no_key", target, False
        return "command", None, True

    env_name = str(getattr(pc, "api_key_env", "") or "").strip()
    if env_name:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", env_name):
            return "no_key", None, False
        if os.environ.get(env_name):
            return "env", env_name, True
        return "no_key", env_name, False

    if _provider_is_local_without_key(provider, pc):
        return "no_key_needed", None, True
    return "no_key", None, False


def _provider_list_entries(providers: dict) -> list[dict]:
    """Return the provider-list rows: name, key source, availability, and roles."""
    from snodo.config import ConfigManager

    manager = ConfigManager()
    written = _written_provider_names(manager)
    roles = _roles_by_provider(providers)
    entries: list[dict] = []
    for name in sorted(providers):
        pc = providers[name]
        source, env_var, available = _key_source_info(name, pc, manager)
        if name not in written and not available:
            continue
        entries.append(
            {
                "name": name,
                "source": source,
                "env_var": env_var,
                "key_available": available,
                "roles": roles.get(name, []),
            }
        )
    return entries


def _source_text(entry: dict) -> str:
    """Render one entry's key source for people without exposing any key."""
    source = entry["source"]
    if source == "config_file":
        return "in config file"
    if source == "encrypted_key_file":
        return "encrypted key file"
    if source == "env":
        return f"environment variable {entry['env_var']}"
    if source == "command":
        return "command"
    if source == "sign_in":
        return "sign-in (signed in)" if entry["key_available"] else "sign-in (not signed in)"
    if source == "no_key_needed":
        return "no key needed"
    if entry.get("env_var"):
        return f"no key ({entry['env_var']} not set)"
    return "no key"


def models_provider_list_command(args) -> int:
    """List configured providers with key source and roles, or emit JSON."""
    from snodo.config import ConfigManager

    providers = ConfigManager().get_providers()
    entries = _provider_list_entries(providers)
    if getattr(args, "json", False):
        from snodo.cli.json_output import emit_json, schema_name

        return emit_json(
            {
                "schema": schema_name("models-provider-list"),
                "ok": True,
                "providers": entries,
            }
        )
    if not entries:
        print("No providers configured. Add a key with: snodo config add <provider> <key>")
        return 0
    print("Providers:")
    name_width = max(max(len(entry["name"]) for entry in entries), len("NAME"))
    source_width = max(max(len(_source_text(entry)) for entry in entries), len("KEY SOURCE"))
    for entry in entries:
        roles = ", ".join(entry["roles"]) if entry["roles"] else "none"
        print(
            f"  {entry['name']:<{name_width}}  "
            f"{_source_text(entry):<{source_width}}  roles: {roles}"
        )
    return 0
