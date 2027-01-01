"""Config command - Manage Snodo configuration and API keys.

FILE: snodo/cli/commands/config_cmd.py
"""

import getpass
import sys
import shlex
import json
from types import SimpleNamespace

import typer

from snodo.config import ConfigManager, ConfigError, DEFAULT_MODEL
from snodo.config_validation import ConfigKeyError, get_config_value, is_secret_config_key, set_config_value
from snodo.cli.commands.config_pull_cmd import config_pull as _config_pull

# ---------------------------------------------------------------------------
# Self-registering Typer app (discovered by snodo/cli/main.py discovery loop)
# ---------------------------------------------------------------------------

COMMAND_NAME = "config"

app = typer.Typer(invoke_without_command=True, help="Manage API keys and configuration")

app.command(name="pull")(_config_pull)


@app.callback()
def _config_callback(
    ctx: typer.Context,
    encrypt_provider_keys: bool = typer.Option(False, "--encrypt-provider-keys", help="Move plaintext provider keys into encrypted files"),
    notify_test: bool = typer.Option(False, "--notify-test", help="Send a test message to every configured notification target"),
):
    """Manage API keys and configuration."""
    if notify_test:
        if ctx.invoked_subcommand is not None:
            raise typer.BadParameter("--notify-test cannot be combined with a subcommand")
        from snodo.cli.commands.notify_cmd import run_notify_test

        raise typer.Exit(run_notify_test())
    if encrypt_provider_keys:
        if ctx.invoked_subcommand is not None:
            raise typer.BadParameter("--encrypt-provider-keys cannot be combined with a subcommand")
        raise typer.Exit(_config_encrypt_provider_keys(ConfigManager()))
    if ctx.invoked_subcommand is None:
        print(ctx.get_help())


@app.command("show")
def config_show():
    """Show configured keys (masked)."""
    args = SimpleNamespace(config_action="show")
    return config_command(args)


@app.command("validate")
def config_validate(json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON")):
    """Validate the user configuration against Snodo's runtime models."""
    from snodo.config_validation import validate_config

    findings = validate_config(ConfigManager())
    ok = not findings
    if json_output:
        print(json.dumps({"schema": "snodo.config.validate.v1", "ok": ok, "findings": findings}, indent=2))
    elif ok:
        print("Configuration is valid.")
    else:
        for finding in findings:
            print(f"{finding['path']}: {finding['message']} Hint: {finding['hint']}")
    return 0 if ok else 1


@app.command("add")
def config_add(
    provider: str = typer.Argument(..., help="Provider name (openai, anthropic, google)"),
    key: str = typer.Argument(None, help="API key"),
    ref: str = typer.Option(None, "--ref", help="Credential reference (env:NAME or command:COMMAND)"),
    credential: bool = typer.Option(False, "--credential", help="Target a named integration credential"),
    user: str = typer.Option(None, "--user", help="Plain user for the named credential"),
):
    """Store an API key or credential reference."""
    args = SimpleNamespace(config_action="add", provider=provider, key=key, ref=ref, credential=credential, user=user)
    return config_command(args)


@app.command("remove")
def config_remove(
    provider: str = typer.Argument(..., help="Provider name to remove"),
    credential: bool = typer.Option(False, "--credential", help="Target a named integration credential"),
):
    """Remove an API key."""
    args = SimpleNamespace(config_action="remove", provider=provider, credential=credential)
    return config_command(args)


@app.command("test")
def config_test():
    """Validate all configured keys."""
    args = SimpleNamespace(config_action="test")
    return config_command(args)


@app.command("set")
def config_set_cmd(
    key: str = typer.Argument(..., help="Config key (e.g., engine.max_subtask_depth)"),
    value: str = typer.Argument(..., help="Value to set"),
):
    """Set a configuration value."""
    args = SimpleNamespace(config_action="set", key=key, value=value)
    return config_command(args)


@app.command("get")
def config_get_cmd(
    key: str = typer.Argument(..., help="Config key (e.g., engine.max_subtask_depth)"),
):
    """Get a configuration value."""
    args = SimpleNamespace(config_action="get", key=key)
    return config_command(args)


@app.command("unset")
def config_unset_cmd(
    key: str = typer.Argument(..., help="Config key or section to remove (e.g., cloud.api_key or oauth)"),
):
    """Remove a configuration setting or section."""
    from snodo.cli.commands.config_unset import unset_config_key

    return unset_config_key(key)


@app.command("validate")
def config_validate_cmd(
    json_output: bool = typer.Option(False, "--json", help="Emit validation findings as JSON"),
):
    """Validate the user configuration against Snodo's runtime models."""
    from snodo.config_validation import validate_config

    findings = validate_config(ConfigManager())
    if json_output:
        import json

        print(json.dumps({"schema": "snodo.config.validate.v1", "ok": not findings, "findings": findings}, indent=2))
    elif not findings:
        print("Config: valid")
    else:
        for finding in findings:
            print(f"{finding['path']} ({finding['section']}): {finding['message']} Hint: {finding['hint']}")
    return 1 if findings else 0



def config_command(args) -> int:
    """Manage Snodo configuration and API keys."""
    mgr = ConfigManager()

    if args.config_action == "show":
        return _config_show(mgr)
    elif args.config_action == "add":
        if getattr(args, "credential", False):
            return _credential_add(mgr, args.provider, getattr(args, "key", None), getattr(args, "ref", None), getattr(args, "user", None))
        if getattr(args, "user", None) is not None:
            print("Error: --user requires --credential", file=sys.stderr)
            return 1
        return _config_add(mgr, args.provider, getattr(args, "key", None), getattr(args, "ref", None))
    elif args.config_action == "remove":
        if getattr(args, "credential", False):
            return _credential_remove(mgr, args.provider)
        return _config_remove(mgr, args.provider)
    elif args.config_action == "test":
        return _config_test(mgr)
    elif args.config_action == "set":
        return _config_set(mgr, args.key, args.value)
    elif args.config_action == "get":
        return _config_get(mgr, args.key)
    else:
        print("Unknown config action. Use: show, add, remove, test, set, get", file=sys.stderr)
        return 1


def _config_encrypt_provider_keys(mgr: ConfigManager) -> int:
    try:
        names = mgr.encrypt_provider_keys()
        credential_names = mgr.encrypt_credential_keys()
    except (ConfigError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if names:
        print(f"Encrypted provider keys: {', '.join(names)}")
    else:
        print("No plaintext provider keys to encrypt.")
    if credential_names:
        print(f"Encrypted credential keys: {', '.join(credential_names)}")
    return 0


def _config_show(mgr: ConfigManager) -> int:
    """Show current configuration."""
    config = mgr.load()
    model = config.get("model", DEFAULT_MODEL)
    providers = mgr.get_providers()

    print(f"Config: {mgr.config_path}")
    print(f"Model:  {model}")
    print()

    configured = []
    references = []
    for name, pc in providers.items():
        if pc.api_key:
            key = mgr.get_key(name)
            if key:
                configured.append((name, key))
        elif pc.api_key_ref:
            scheme, _, target = pc.api_key_ref.strip().partition(":")
            if scheme == "command":
                try:
                    command = shlex.split(target)[0]
                except (ValueError, IndexError):
                    command = "[invalid]"
                display_ref = f"command:{command} [arguments hidden]"
            else:
                display_ref = pc.api_key_ref.strip()
            references.append((name, display_ref))
        elif pc.api_key_env:
            key = mgr.get_key(name)
            if key:
                configured.append((name, key))

    oauth_providers = [name for name, pc in providers.items() if getattr(pc, "auth", "") == "chatgpt-oauth"]
    if configured:
        print("API Keys:")
        for name, key in configured:
            print(f"  {name}: {ConfigManager.mask_key(key)}")
    elif not references and not oauth_providers:
        print("No API keys configured.")
        print("  Add one: snodo config add <provider> <key>")
    if oauth_providers:
        from snodo.infrastructure.chatgpt_oauth import chatgpt_sign_in_state

        for name in oauth_providers:
            if chatgpt_sign_in_state() is not None:
                print(f"  {name}: signed in")
            else:
                print(f"  {name}: not signed in; run snodo models --provider {name} --authenticate")
    if references:
        print("Credential references:")
        for name, reference in references:
            print(f"  {name}: {reference}")
    credentials = mgr.get_credentials()
    if credentials:
        print("\nCredentials:")
        for name, credential in credentials.items():
            print(f"  {name}:")
            print(f"    user: {credential.user or '(not set)'}")
            if credential.api_key:
                key = mgr.get_credential_key(name)
                source = "encrypted" if credential.api_key.startswith("@keys/") else "literal"
                print(f"    key: {ConfigManager.mask_key(key)} (source: {source})")
            elif credential.api_key_ref:
                scheme, _, target = credential.api_key_ref.strip().partition(":")
                if scheme == "command":
                    try:
                        command = shlex.split(target)[0]
                    except (ValueError, IndexError):
                        command = "[invalid]"
                    reference = f"command:{command} [arguments hidden]"
                else:
                    reference = credential.api_key_ref.strip()
                print(f"    key: {reference} (source: reference)")
            elif credential.api_key_env:
                print(f"    key: env:{credential.api_key_env} (source: environment)")
            else:
                print("    key: (not set)")
    notifications = config.get("notifications", {})
    targets = notifications.get("targets", []) if isinstance(notifications, dict) else []
    if targets:
        print("\nNotifications:")
        for index, target in enumerate(targets, 1):
            if isinstance(target, dict):
                name = target.get("name") or f"target {index}"
                print(f"  {name}: {target.get('type', 'unknown')} (URL: [redacted], credentials: [redacted])")
        print(f"  Events: {', '.join(notifications.get('events', ['job_finished', 'task_halted', 'authorization_needed', 'job_silent']))}")
        print(f"  Silence threshold: {notifications.get('silence_threshold_seconds', 900)} seconds")
    else:
        print("\nNo notification targets configured.")
    return 0


def _prompt_for_key(name: str) -> str | None:
    """Ask for a key at a terminal without showing it; None on cancel or empty."""
    if not sys.stdin.isatty():
        return None
    try:
        key = getpass.getpass(f"API key for {name}: ")
    except (EOFError, KeyboardInterrupt, OSError):
        return None
    return key or None


def _config_add(mgr: ConfigManager, provider: str, key: str = None, ref: str = None) -> int:
    """Add an API key or credential reference."""
    try:
        if key is None and not ref:
            key = _prompt_for_key(provider)
        if bool(key) == bool(ref):
            raise ConfigError("Provide exactly one API key or --ref credential reference")
        if ref:
            mgr.add_key_reference(provider, ref)
            scheme, _, target = ref.strip().partition(":")
            if scheme == "command":
                try:
                    target = shlex.split(target)[0]
                except (ValueError, IndexError):
                    target = "[invalid]"
                safe_ref = f"command:{target} [arguments hidden]"
            else:
                safe_ref = ref.strip()
            print(f"✓ Stored {provider} credential reference: {safe_ref}")
        else:
            mgr.add_key(provider, key)
            masked = ConfigManager.mask_key(key)
            print(f"✓ Stored {provider} key: {masked}")
        return 0
    except Exception as e:
        message = str(e)
        if ref and "Invalid credential reference" in message:
            message = "Invalid credential reference; expected env:NAME or command:COMMAND"
        print(f"Error: {message}", file=sys.stderr)
        return 1


def _credential_add(mgr: ConfigManager, name: str, key: str = None, ref: str = None, user: str = None) -> int:
    """Store a named integration credential without exposing its values."""
    try:
        if key is None and not ref:
            key = _prompt_for_key(name)
        if bool(key) == bool(ref):
            raise ConfigError("Provide exactly one API key or --ref credential reference")
        if ref:
            mgr.add_credential_key_reference(name, ref)
            scheme, _, target = ref.strip().partition(":")
            if scheme == "command":
                try:
                    target = shlex.split(target)[0]
                except (ValueError, IndexError):
                    target = "[invalid]"
                safe_ref = f"command:{target} [arguments hidden]"
            else:
                safe_ref = ref.strip()
            output = f"✓ Stored {name} credential reference: {safe_ref}"
        else:
            mgr.remove_credential_key(name)
            mgr.add_credential_key(name, key)
            output = f"✓ Stored {name} key: {ConfigManager.mask_key(key)}"
        if user is not None:
            mgr.set_credential_user(name, user)
        print(output)
        return 0
    except (ConfigError, OSError, ValueError):
        print("Error: Unable to store credential; check the name, key and reference", file=sys.stderr)
        return 1


def _credential_remove(mgr: ConfigManager, name: str) -> int:
    """Remove the complete named credential, including its user."""
    try:
        credentials = mgr.get_credentials()
        if name not in credentials:
            print(f"No credential found: {name}", file=sys.stderr)
            return 1
        config = mgr.load()
        del config["credentials"][name]
        mgr.save(config)
        print(f"✓ Removed {name} credential")
        return 0
    except (ConfigError, OSError, ValueError):
        print("Error: Unable to remove credential", file=sys.stderr)
        return 1


def _config_remove(mgr: ConfigManager, provider: str) -> int:
    """Remove an API key."""
    if mgr.remove_key(provider):
        print(f"✓ Removed {provider} credential")
        return 0
    else:
        print(f"No key found for provider: {provider}", file=sys.stderr)
        return 1


def _config_test(mgr: ConfigManager) -> int:
    """Test all configured API keys."""
    providers = mgr.get_providers()
    any_key = any(mgr.get_key(name) for name in providers)
    any_oauth = any(getattr(pc, "auth", "") == "chatgpt-oauth" for pc in providers.values())
    if not any_key and not any_oauth:
        print("No API keys configured. Add one first:")
        print("  snodo config add <provider> <key>")
        return 1

    print("Testing API keys...")
    results = mgr.test_keys()
    oauth_providers = [
        name for name, pc in providers.items()
        if getattr(pc, "auth", "") == "chatgpt-oauth"
    ]
    if oauth_providers:
        from snodo.infrastructure.chatgpt_oauth import chatgpt_sign_in_state

        signed_in = chatgpt_sign_in_state() is not None
        for provider in oauth_providers:
            results[provider] = "signed in" if signed_in else "not signed in"
    has_invalid = False
    for provider, status in results.items():
        if status == "valid":
            print(f"  {provider}: ✓ valid")
        elif status == "signed in":
            print(f"  {provider}: ✓ signed in")
        elif status == "not signed in":
            print(f"  {provider}: ✗ not signed in; run snodo models --provider {provider} --authenticate")
        elif status == "untestable":
            print(f"  {provider}: ? untestable")
        else:
            reason = getattr(mgr, "test_key_reasons", {}).get(provider, "")
            suffix = f" ({reason})" if reason else ""
            print(f"  {provider}: ✗ invalid{suffix}")
            has_invalid = True
    return 1 if has_invalid else 0


def _config_set(mgr: ConfigManager, key: str, value: str) -> int:
    """Set a config value using dot notation."""
    parts = key.split(".", 1)
    if len(parts) == 2 and parts[0] == "engine":
        engine_key = parts[1]
        if engine_key in ("max_subtask_depth", "max_session_age_days", "token_ttl_seconds"):
            try:
                int_value = int(value)
            except ValueError:
                print(f"Error: {engine_key} must be an integer", file=sys.stderr)
                return 1
            try:
                mgr.set_engine_value(engine_key, int_value)
            except (ValueError, ConfigError) as e:
                print(f"Error: {e}", file=sys.stderr)
                return 1
        else:
            mgr.set_engine_value(engine_key, value)
        print(f"Set {key} = {value}")
        return 0
    elif len(parts) == 2 and parts[0] == "llm":
        return _set_llm_value(mgr, parts[1], value)
    elif key == "model":
        try:
            mgr.set_model(value)
        except (ConfigError, ValueError) as e:
            print(f"Error setting model: {e}", file=sys.stderr)
            return 1
        print(f"Set model = {value}")
        return 0
    elif key.startswith(("providers.", "credentials.", "cloud.", "notifications.", "model_selection.")):
        try:
            import yaml

            set_config_value(mgr, key, _parse_config_value(key, value))
        except (ConfigKeyError, ConfigError, ValueError, yaml.YAMLError) as e:
            print(f"Error setting {key}: {e}", file=sys.stderr)
            return 1
        print(f"Set {key} = {'[redacted]' if is_secret_config_key(key) else value}")
        return 0
    else:
        print(f"Error: Unknown config key: {key}", file=sys.stderr)
        return 1


def _config_get(mgr: ConfigManager, key: str) -> int:
    """Get a config value using dot notation."""
    parts = key.split(".", 1)
    if len(parts) == 2 and parts[0] == "engine":
        value = mgr.get_engine_value(parts[1])
        if value is None:
            print(f"Not set: {key}", file=sys.stderr)
            return 1
        print(value)
        return 0
    elif len(parts) == 2 and parts[0] == "llm":
        return _get_llm_value(parts[1])
    elif key == "model":
        print(mgr.get_model())
        return 0
    elif key.startswith(("providers.", "credentials.", "cloud.", "notifications.", "model_selection.")):
        try:
            value = get_config_value(mgr, key)
        except ConfigKeyError as e:
            print(f"Error reading {key}: {e}", file=sys.stderr)
            return 1
        print("[redacted]" if is_secret_config_key(key) and value else ("" if is_secret_config_key(key) else value))
        return 0
    else:
        print(f"Error: Unknown config key: {key}", file=sys.stderr)
        return 1


def _parse_config_value(key: str, value: str):
    """Parse a CLI config value, using the model_selection field type."""
    import yaml

    if not key.startswith("model_selection."):
        return yaml.safe_load(value)
    from typing import Literal, get_args, get_origin

    from snodo.compiler.models import ModelSelectionConfig

    field = ModelSelectionConfig.model_fields.get(key.split(".", 1)[1])
    loaded = yaml.safe_load(value)
    if field is None:
        return loaded
    annotation = field.annotation
    origin = get_origin(annotation)
    args = get_args(annotation)
    if origin is list:
        if isinstance(loaded, list):
            return loaded
        if not value.strip():
            return []
        return [item.strip() for item in value.split(",") if item.strip()]
    if annotation is str or str in args or (
        origin is Literal and args and all(isinstance(arg, str) for arg in args)
    ):
        if isinstance(loaded, str):
            return loaded
        if loaded is None and key.endswith(".model"):
            return None
        # YAML 1.1 reads bare on/off/yes/no as booleans; keep text fields textual.
        return value.strip()
    return loaded


# Settable llm.* keys and their value type.  The list mirrors the typed
# fields of LlmConfig (snodo.infrastructure.config) so every operator-facing
# knob can be set without hand-editing YAML.  All role models (coder,
# validator, classifier) are plain strings; the value is deliberately NOT
# checked against the provider catalog — local or self-hosted models are
# legitimate and appear in no catalog.  "list" values are given as
# comma-separated strings.  The deprecated wave.max_tokens /
# wave.temperature are deliberately absent — they moved to classifier.*
# (ADR 020).
_LLM_SETTABLE_KEYS = {
    "num_retries": int,
    "coder.model": str,
    "coder.reasoning_effort": str,
    "coder.max_tokens": int,
    "coder.max_tool_turns": int,
    "coder.timeout_seconds": int,
    "coder.silence_timeout_seconds": int,
    "coder.concurrency": int,
    "validator.model": str,
    "validator.fallback": list,
    "validator.max_tokens": int,
    "validator.max_tool_turns": int,
    "validator.reasoning_effort": str,
    "classifier.model": str,
    "classifier.max_tokens": int,
    "classifier.temperature": float,
    "recon.num_agents": int,
    "recon.reasoning_effort": str,
    "recon.models": list,
    "recon.max_tokens": int,
    "recon.max_tool_turns": int,
    "recon.deadline_seconds": int,
    "wave.max_age_days": int,
    "wave.max_idle_days": int,
}

_REASONING_EFFORT_KEYS = {
    "coder.reasoning_effort",
    "validator.reasoning_effort",
    "recon.reasoning_effort",
}

# Keys that moved section; used to point the user at the new name.
_LLM_MOVED_KEYS = {
    "wave.max_tokens": "classifier.max_tokens",
    "wave.temperature": "classifier.temperature",
    "validator_llm.model": "validator.model",
}


def _set_llm_value(mgr: ConfigManager, subkey: str, value: str) -> int:
    """Set an llm.* config value."""
    if subkey in _LLM_MOVED_KEYS:
        print(
            f"Error: llm.{subkey} moved to llm.{_LLM_MOVED_KEYS[subkey]}.",
            file=sys.stderr,
        )
        return 1

    if subkey not in _LLM_SETTABLE_KEYS:
        print(f"Error: Unknown llm key: llm.{subkey}", file=sys.stderr)
        print(f"Valid: {', '.join(sorted(_LLM_SETTABLE_KEYS))}", file=sys.stderr)
        return 1

    value_type = _LLM_SETTABLE_KEYS[subkey]
    if subkey in _REASONING_EFFORT_KEYS:
        from snodo.infrastructure.config import REASONING_EFFORT_LEVELS

        if value == "":
            config = mgr.load()
            section, _, field = subkey.partition(".")
            config.get("llm", {}).get(section, {}).pop(field, None)
            mgr.save(config)
            print(f"Unset llm.{subkey}")
            return 0
        if value not in REASONING_EFFORT_LEVELS:
            levels = ", ".join(REASONING_EFFORT_LEVELS)
            print(f"Error: llm.{subkey} must be one of: {levels}", file=sys.stderr)
            return 1
    if value_type is list:
        parsed: object = [item.strip() for item in value.split(",") if item.strip()]
        if not parsed and (subkey != "validator.fallback" or value.strip()):
            print(f"Error: llm.{subkey} must be a non-empty comma-separated list", file=sys.stderr)
            return 1
    else:
        try:
            parsed = value_type(value)
        except ValueError:
            print(f"Error: llm.{subkey} must be a {value_type.__name__}", file=sys.stderr)
            return 1

    section, sep, field = subkey.partition(".")
    path = ("llm", section, field) if sep else ("llm", subkey)
    if subkey == "validator.fallback":
        # The targeted YAML editor's absent-path block-list insertion is not
        # correctly indented. Save the loaded mapping so first writes,
        # replacements, and empty lists remain valid YAML.
        config = mgr.load()
        config.setdefault("llm", {}).setdefault("validator", {})["fallback"] = parsed
        mgr.save(config)
    else:
        try:
            mgr.set_value(path, parsed)
        except (ConfigError, ValueError) as e:
            print(f"Error setting llm.{subkey}: {e}", file=sys.stderr)
            return 1
    print(f"Set llm.{subkey} = {value}")
    return 0


def _get_llm_value(subkey: str) -> int:
    """Get an llm.* config value (reads config, returns default when absent)."""
    from snodo.infrastructure.config import load_llm_config

    if subkey in _LLM_MOVED_KEYS:
        print(
            f"Error: llm.{subkey} moved to llm.{_LLM_MOVED_KEYS[subkey]}.",
            file=sys.stderr,
        )
        return 1

    llm_cfg = load_llm_config()
    section, sep, field = subkey.partition(".")
    if sep:
        obj: object = getattr(llm_cfg, section, None)
    else:
        section, field, obj = "", subkey, llm_cfg
    if obj is None or not hasattr(obj, field):
        print(f"Error: Unknown llm key: llm.{subkey}", file=sys.stderr)
        print(f"Valid: {', '.join(sorted(_LLM_SETTABLE_KEYS))}", file=sys.stderr)
        return 1

    value = getattr(obj, field)
    if hasattr(value, "model_dump"):
        # Named a sub-model (e.g. "wave"), not a value.
        print(f"Error: Unknown llm key: llm.{subkey}", file=sys.stderr)
        print(f"Valid: {', '.join(sorted(_LLM_SETTABLE_KEYS))}", file=sys.stderr)
        return 1
    if subkey in _REASONING_EFFORT_KEYS and value is None:
        print(f"Not set: llm.{subkey}", file=sys.stderr)
        return 1
    if isinstance(value, list):
        print(", ".join(str(v) for v in value))
    else:
        print(value)
    return 0
