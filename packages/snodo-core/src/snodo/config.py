"""Configuration and API key management for Snodo.

FILE: snodo/config.py

Manages user configuration stored at ~/.snodo/config.yml:
- API key storage with secure file permissions (600)
- Model selection defaults
- Key validation via liteLLM
"""

import copy
import os
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
import threading
from fnmatch import fnmatchcase
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, Field, model_validator

from snodo.paths import resolve_home


class ProviderModelRoute(BaseModel):
    """A model-ID glob and the LiteLLM provider route to use for it."""
    model_config = {"extra": "forbid"}
    match: str
    litellm_provider: str


class CredentialConfig(BaseModel):
    """Named integration credential, separate from model providers."""

    model_config = {"extra": "forbid"}
    user: str = ""
    api_key: str = ""
    api_key_env: str = ""
    api_key_ref: str = ""


class ProviderConfig(BaseModel):
    """Provider configuration with API credential env var and /models endpoint."""
    api_key: str = ""
    api_key_env: str = ""
    api_key_ref: str = ""
    models_endpoint: str = ""
    account_id: str = ""
    account_id_env: str = ""
    base_url: str = ""
    decision_url: str = ""
    litellm_provider: str = ""
    model_routes: list[ProviderModelRoute] = Field(default_factory=list)
    extra_headers: Dict[str, str] = Field(default_factory=dict)
    probe_model: str = ""
    catalog_provider: str = ""
    auth: str = ""

    @model_validator(mode="after")
    def validate_auth(self):
        if self.auth and self.auth != "chatgpt-oauth":
            raise ValueError("auth must be one of: chatgpt-oauth")
        if self.auth and any((self.api_key, self.api_key_env, self.api_key_ref)):
            raise ValueError("An OAuth provider takes no API key (api_key, api_key_env, or api_key_ref).")
        return self


DEFAULT_CLOUD_MODELS_URL = "https://models.snodo.dev/v1"


DEFAULT_PROVIDER_CATALOG: Dict[str, ProviderConfig] = {
    "anthropic": ProviderConfig(
        api_key_env="ANTHROPIC_API_KEY",
        models_endpoint="https://api.anthropic.com/v1/models",
        probe_model="claude-3-haiku-20240307",
    ),
    "openai": ProviderConfig(
        api_key_env="OPENAI_API_KEY",
        models_endpoint="https://api.openai.com/v1/models",
        probe_model="gpt-4o-mini",
    ),
    "openrouter": ProviderConfig(
        api_key_env="OPENROUTER_API_KEY",
        models_endpoint="https://openrouter.ai/api/v1/models",
        probe_model="openai/gpt-4o-mini",
    ),
    "google": ProviderConfig(
        api_key_env="GEMINI_API_KEY",
        models_endpoint="https://generativelanguage.googleapis.com/v1beta/models",
        probe_model="gemini/gemini-2.0-flash",
    ),
    "cloudflare": ProviderConfig(
        api_key_env="CLOUDFLARE_API_KEY",
        account_id_env="CLOUDFLARE_ACCOUNT_ID",
        models_endpoint="https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1/models",
        extra_headers={"x-session-affinity": "{task_id}"},
        probe_model="@cf/meta/llama-3.1-8b-instruct",
    ),
    "deepseek": ProviderConfig(
        api_key_env="DEEPSEEK_API_KEY",
        models_endpoint="https://api.deepseek.com/models",
        probe_model="deepseek/deepseek-chat",
    ),
    "nvidia": ProviderConfig(
        api_key_env="NVIDIA_API_KEY",
        base_url="https://integrate.api.nvidia.com/v1",
        models_endpoint="https://integrate.api.nvidia.com/v1/models",
        litellm_provider="openai",
    ),
}


DEFAULT_MODEL = "claude-sonnet-4-20250514"

# Audit ingest and tunnel provisioning are separate workers on separate
# hosts. Each gets its own config key so a tunnel request can never
# inherit the ingest base (and be answered with event-batch validation
# errors), and vice versa.
DEFAULT_CLOUD_API_URL = "https://api.snodo.dev"
DEFAULT_TUNNEL_API_URL = "https://app.snodo.dev"
DEFAULT_CONFIG_API_URL = "https://app.snodo.dev/v1/config"
DEFAULT_CLOUD_LIVENESS_URL = "https://app.snodo.dev"
DEFAULT_CLOUD_OAUTH_METADATA_URL = "https://mcp-auth.snodo.dev/.well-known/oauth-authorization-server"
_cloud_model_credential_resolver = None
_chatgpt_oauth_credential_resolver = None

# In-memory parsed-config cache keyed by (path, mtime_ns, size).
_config_cache: dict[tuple[str, int, int], dict] = {}
_config_cache_lock = threading.Lock()


def register_cloud_model_credential_resolver(resolver) -> None:
    """Register the foundation-layer cloud credential capability."""
    global _cloud_model_credential_resolver
    _cloud_model_credential_resolver = resolver


def register_chatgpt_oauth_credential_resolver(resolver) -> None:
    """Register the foundation-layer ChatGPT OAuth refresh capability."""
    global _chatgpt_oauth_credential_resolver
    _chatgpt_oauth_credential_resolver = resolver


def derive_liveness_url(api_url: str) -> str:
    """Derive the liveness endpoint base URL from a cloud API URL.

    Liveness is served at ``https://app.snodo.dev/i/{jti}``, while audit ingest
    stays on the API origin (``https://api.snodo.dev``).

    Derivation rule:
    1. If the hostname has an 'api' label or prefix (e.g. 'api.snodo.dev',
       'api.staging.snodo.dev', 'api-staging.snodo.dev'), replace it with 'app'
       to address the app origin of that deployment.
    2. If the host does not carry the production shape (e.g. a localhost port,
       an IP address, or a staging / self-hosted domain with no 'api' label),
       leave the host and port unchanged so local and single-host setups work
       without separate configuration.
    3. Preserve a custom base path, but remove a legacy trailing /v1.
    """
    cleaned = (api_url or "").strip()
    if not cleaned:
        cleaned = DEFAULT_CLOUD_API_URL

    if "://" not in cleaned:
        parsed = urlsplit(f"https://{cleaned}")
        scheme = "https"
    else:
        parsed = urlsplit(cleaned)
        scheme = parsed.scheme or "https"

    hostname = (parsed.hostname or "").lower()
    port = parsed.port

    # Rule 1: Replace leading 'api.' or 'api-' or exact 'api' with 'app'.
    if hostname.startswith("api."):
        new_hostname = "app." + hostname[4:]
    elif hostname.startswith("api-"):
        new_hostname = "app-" + hostname[4:]
    elif hostname == "api":
        new_hostname = "app"
    else:
        # Rule 2: Leave non-production hosts unchanged.
        new_hostname = hostname

    userinfo = ""
    if "@" in parsed.netloc:
        userinfo = parsed.netloc.split("@", 1)[0] + "@"

    if ":" in new_hostname and not new_hostname.startswith("["):
        host_part = f"[{new_hostname}]"
    else:
        host_part = new_hostname

    if port is not None:
        netloc = f"{userinfo}{host_part}:{port}"
    else:
        netloc = f"{userinfo}{host_part}"

    raw_path = parsed.path.rstrip("/")
    return f"{scheme}://{netloc}{raw_path.removesuffix('/v1')}"


def get_cloud_ingest_url(config: dict) -> str:
    """Return the audit ingest base URL (``cloud.api_url``).

    ``cloud_sync`` appends ``/i/{jti}`` to this value.
    """
    cloud = config.get("cloud") if isinstance(config, dict) else None
    if isinstance(cloud, dict):
        for key in ("api_url", "base_url"):
            value = cloud.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return DEFAULT_CLOUD_API_URL


def get_cloud_oauth_metadata_url(config: dict) -> str:
    """Return the cloud OAuth authorization-server metadata URL."""
    return _cloud_url(config, "oauth_metadata_url", DEFAULT_CLOUD_OAUTH_METADATA_URL)


def get_cloud_tunnel_url(config: dict) -> str:
    """Return the tunnel worker base URL (``cloud.tunnel_api_url``).

    Configs written before the ingest/tunnel split have no
    ``tunnel_api_url``; they resolve to the default tunnel host. The
    fallback is deliberately *not* ``cloud.api_url`` — that host runs
    ingest, which answers tunnel requests as malformed event batches.
    """
    return _cloud_url(config, "tunnel_api_url", DEFAULT_TUNNEL_API_URL)


def get_cloud_config_api_url(config: dict) -> str:
    """Return the shared config service URL (``cloud.config_api_url``)."""
    return _cloud_url(config, "config_api_url", DEFAULT_CONFIG_API_URL)


def get_cloud_liveness_url(config: dict) -> str:
    """Return the liveness endpoint base URL.

    Derives the app origin from ``cloud.api_url``
    (one knob stays one knob). If an explicit ``cloud.liveness_url`` or
    ``cloud.liveness_api_url`` override is configured, it is used as the
    escape hatch.
    """
    cloud = config.get("cloud") if isinstance(config, dict) else None
    if isinstance(cloud, dict):
        for key in ("liveness_url", "liveness_api_url"):
            override = cloud.get(key)
            if isinstance(override, str) and override.strip():
                ov = override.strip().rstrip("/")
                return ov.removesuffix("/v1")

    api_url = get_cloud_ingest_url(config)
    return derive_liveness_url(api_url)


def get_cloud_lease_url(config: dict) -> str:
    """Return the cloud app host used to mint session admission leases.

    The caller appends ``/m``. An explicit
    ``cloud.lease_url`` or ``cloud.lease_api_url`` can point at a separate app
    host; otherwise the app origin is derived from ``cloud.api_url``.
    """
    cloud = config.get("cloud") if isinstance(config, dict) else None
    if isinstance(cloud, dict):
        for key in ("lease_url", "lease_api_url"):
            override = cloud.get(key)
            if isinstance(override, str) and override.strip():
                ov = override.strip()
                return ov.rstrip("/")

    api_url = get_cloud_ingest_url(config)
    return derive_liveness_url(api_url)


def _cloud_url(config: dict, key: str, default: str) -> str:
    cloud = config.get("cloud") if isinstance(config, dict) else None
    value = cloud.get(key) if isinstance(cloud, dict) else None
    if isinstance(value, str) and value.strip():
        return value.strip()
    return default


# Provider-to-model prefix mapping for key resolution
PROVIDER_MODEL_PREFIXES = {
    "openai": ["gpt-", "o1-", "o3-"],
    "anthropic": ["claude-"],
    "google": ["gemini/", "gemini-"],
    "cloudflare": ["cloudflare/", "openai/@cf/", "@cf/"],
    "deepseek": ["deepseek/"],
    "snodo-cloud": ["snodo-cloud/"],
}

# Alias map: litellm provider name → snodo config key.
# litellm.get_llm_provider() returns "gemini" but snodo's config
# key is "google".  Other names pass through unchanged.
_PROVIDER_ALIASES: dict[str, str] = {
    "gemini": "google",
}


@contextmanager
def provider_env(model: str):
    """Expose model configuration without injecting credentials into the process.

    In-process LiteLLM calls receive ``api_key`` directly.  The context remains
    for callers that use it as a configuration scope, but deliberately does not
    write API keys to environment variables shared by concurrent calls.
    """
    mgr = ConfigManager()
    yield mgr


class ConfigError(Exception):
    """Configuration error."""


def _render_flow_value(value: Any) -> str:
    """Render one value for insertion into a YAML flow collection."""
    dumped = yaml.safe_dump(value, default_flow_style=True, sort_keys=False, width=10**9)
    lines = dumped.splitlines()
    if lines and lines[-1] == "...":
        lines = lines[:-1]
    return "\n".join(lines)


def _render_flow_entry(path: tuple[str, ...], value: Any) -> str:
    """Render the missing suffix of *path* as one flow-mapping entry."""
    addition: Any = value
    for component in reversed(path):
        addition = {component: addition}
    dumped = yaml.safe_dump(
        addition, default_flow_style=True, sort_keys=False, width=10**9
    ).strip()
    if dumped.startswith("{") and dumped.endswith("}"):
        dumped = dumped[1:-1].strip()
    return dumped


def _insert_into_flow_mapping(text: str, node: yaml.MappingNode, entry: str) -> str:
    open_index = node.start_mark.index
    close_index = node.end_mark.index - 1
    inner = text[open_index + 1:close_index]
    if not inner.strip():
        replacement = entry
    else:
        content = inner.rstrip()
        trailing = inner[len(content):]
        if content.endswith(","):
            replacement = content + " " + entry + trailing
        else:
            replacement = content + ", " + entry + trailing
    return text[:open_index + 1] + replacement + text[close_index:]


def _remove_from_flow_mapping(
    text: str,
    parent: yaml.MappingNode,
    key_node: yaml.Node,
    value_node: yaml.Node,
) -> str:
    map_open = parent.start_mark.index
    map_close = parent.end_mark.index - 1
    start = key_node.start_mark.index
    end = value_node.end_mark.index
    after = end
    while after < map_close and text[after] in " \t":
        after += 1
    if after < map_close and text[after] == ",":
        delete_end = after + 1
        while delete_end < map_close and text[delete_end] in " \t":
            delete_end += 1
        return text[:start] + text[delete_end:]
    before = start - 1
    while before > map_open and text[before] != ",":
        before -= 1
    if before > map_open and text[before] == ",":
        return text[:before] + text[end:]
    return text[:map_open + 1] + text[map_close:]


def _edit_flow_yaml(
    text: str,
    path: tuple[str, ...],
    value: Any = None,
    remove: bool = False,
) -> Optional[str]:
    """Edit a value whose parent mapping is written in flow style."""
    if not text.strip():
        return None
    try:
        root = yaml.compose(text)
    except yaml.YAMLError:
        return None
    node = root
    chain: list[tuple[yaml.MappingNode, yaml.Node, yaml.Node]] = []
    for depth, key in enumerate(path):
        if not isinstance(node, yaml.MappingNode):
            return None
        match = None
        for key_node, value_node in node.value:
            if isinstance(key_node, yaml.ScalarNode) and str(key_node.value) == key:
                match = (key_node, value_node)
        if match is None:
            if not node.flow_style or remove:
                return None
            entry = _render_flow_entry(path[depth:], value)
            return _insert_into_flow_mapping(text, node, entry)
        chain.append((node, match[0], match[1]))
        node = match[1]
    parent, key_node, value_node = chain[-1]
    if not parent.flow_style:
        return None
    if remove:
        return _remove_from_flow_mapping(text, parent, key_node, value_node)
    return (
        text[:value_node.start_mark.index]
        + _render_flow_value(value)
        + text[value_node.end_mark.index:]
    )


class ConfigManager:
    """Manages Snodo user configuration.

    Config file: ~/.snodo/config.yml
    Enforces 600 permissions on the config file.
    """

    def __init__(self, config_dir: Optional[Path] = None):
        """Initialize config manager.

        Args:
            config_dir: Override config directory (default: ~/.snodo)
        """
        self.config_dir = config_dir or resolve_home()
        self.config_path = self.config_dir / "config.yml"

    def load(self) -> dict:
        """Load configuration from disk.

        Returns:
            Configuration dict (empty dict if file doesn't exist)

        Raises:
            ConfigError: If config.yml uses the legacy ``api_keys`` format
                instead of the ``providers`` section.
        """
        try:
            stat_result = os.stat(self.config_path)
        except FileNotFoundError:
            return copy.deepcopy(self._default_config())

        key = (str(self.config_path), stat_result.st_mtime_ns, stat_result.st_size)
        with _config_cache_lock:
            cached = _config_cache.get(key)
        if cached is not None:
            return copy.deepcopy(cached)

        try:
            with open(self.config_path) as f:
                data = yaml.safe_load(f) or {}
        except yaml.YAMLError as e:
            raise ConfigError(f"Invalid config file: {e}") from e

        # Reject legacy api_keys-only configs — providers is the only schema
        if data.get("api_keys") and not data.get("providers"):
            raise ConfigError(
                "Legacy api_keys config detected. "
                "Migrate to the providers section. See docs."
            )

        # Ensure required keys exist
        data.setdefault("model", DEFAULT_MODEL)
        data.setdefault("engine", {"max_subtask_depth": 3, "max_session_age_days": 30, "token_ttl_seconds": 600})
        with _config_cache_lock:
            _config_cache[key] = copy.deepcopy(data)
        return data

    def _default_config(self) -> dict:
        return {
            "model": DEFAULT_MODEL,
            "engine": {"max_subtask_depth": 3, "max_session_age_days": 30, "token_ttl_seconds": 600},
            "cloud": {
                "api_key": "",
                "api_url": DEFAULT_CLOUD_API_URL,
                "tunnel_api_url": DEFAULT_TUNNEL_API_URL,
                "config_api_url": DEFAULT_CONFIG_API_URL,
                "sync_enabled": False,
                # Liveness push interval: at most one push per interval, and at
                # least one while a session is running (Fixes #323). Lower it
                # to hear from a quiet run more often, knowing the cost.
                "liveness_interval_seconds": 60,
            },
            "mcp": {
                "port": 55441,
            },
            "opencode": {
                "session_token_warning": 150000,
                "session_reset_on_model_change": False,
            },
        }

    def get_integrations_file(self) -> Optional[Path]:
        """Return the configured integrations file path, or None when unset.

        The path comes from the optional top-level ``integrations_file`` key in
        config.yml. ``~`` is expanded and relative paths resolve against the
        snodo home (this manager's config directory).
        """
        value = self.load().get("integrations_file")
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip():
            raise ConfigError("integrations_file must be a non-empty path string")
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = self.config_dir / path
        return path

    def get_model_selection(self) -> Optional[dict]:
        """Return the raw top-level model-selection configuration, if present."""
        config = self.load()
        value = config.get("model_selection")
        return value if isinstance(value, dict) else None

    def get_providers(self) -> Dict[str, ProviderConfig]:
        """Return configured providers, merged with defaults.

        Config.yml ``providers`` section overrides default catalog entries.
        Unlisted providers get their default values.
        """
        config = self.load()
        providers_raw = config.get("providers", {})

        result: Dict[str, ProviderConfig] = {}
        if isinstance(providers_raw, dict):
            for name, raw in providers_raw.items():
                if isinstance(raw, dict):
                    catalog = DEFAULT_PROVIDER_CATALOG.get(name)
                    if catalog is None:
                        result[name] = ProviderConfig(**raw)
                        continue

                    merged = catalog.model_dump()
                    merged.update(raw)
                    if raw.get("auth"):
                        # OAuth providers must not inherit API-key credentials.
                        for field in ("api_key", "api_key_env", "api_key_ref"):
                            if field not in raw:
                                merged[field] = ""
                    result[name] = ProviderConfig(**merged)

        # Merge in defaults for providers not in config
        for name, pc in DEFAULT_PROVIDER_CATALOG.items():
            if name not in result:
                result[name] = pc
        if "snodo-cloud" not in result:
            from snodo.cloud_urls import resolve_cloud_urls

            base = resolve_cloud_urls(config)["models"]["url"]
            result["snodo-cloud"] = ProviderConfig(
                models_endpoint=(base.rstrip("/") + "/models") if base else "",
                base_url=base or "",
                litellm_provider="openai",
                catalog_provider="snodo-cloud",
            )
        return result

    def get_credentials(self) -> Dict[str, CredentialConfig]:
        """Read only explicitly configured integration credentials."""
        raw = self.load().get("credentials", {})
        if not isinstance(raw, dict):
            raise ConfigError("Invalid credentials section: expected a mapping")
        result = {}
        for name, entry in raw.items():
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name):
                raise ConfigError("Invalid credential name")
            if not isinstance(entry, dict):
                raise ConfigError(f"Invalid configuration for credential '{name}'")
            try:
                result[name] = CredentialConfig(**entry)
            except (ValueError, TypeError):
                raise ConfigError(f"Invalid configuration for credential '{name}'") from None
        return result

    def get_credential_key(self, name: str) -> Optional[str]:
        """Resolve a named integration credential without exposing failures' values."""
        credential = self.get_credentials().get(name)
        if credential is None:
            return None
        if credential.api_key:
            if credential.api_key.startswith("@keys/"):
                from snodo.provider_key_files import decrypt, provider_file

                try:
                    if credential.api_key != f"@keys/credential.{name}.key":
                        raise ValueError("Invalid credential key reference")
                    return decrypt(provider_file(f"credential.{name}"))
                except Exception:
                    raise ConfigError(f"Unable to decrypt API key for credential '{name}'") from None
            return credential.api_key
        if credential.api_key_ref:
            try:
                return self._resolve_key_reference(credential.api_key_ref)
            except ConfigError:
                raise ConfigError(f"Unable to resolve API key for credential '{name}'") from None
        if credential.api_key_env:
            return os.environ.get(credential.api_key_env) or None
        return None

    def get_credential_user(self, name: str) -> Optional[str]:
        """Return the configured user, or None for an unknown or empty user."""
        credential = self.get_credentials().get(name)
        return credential.user or None if credential else None

    @staticmethod
    def _validate_credential_name(name: str) -> None:
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name):
            raise ConfigError("Invalid credential name")

    def add_credential_key(self, name: str, key: str) -> None:
        """Store a literal API key for a named integration."""
        self._validate_credential_name(name)
        if not key:
            raise ConfigError("API key cannot be empty")
        self.set_value(("credentials", name, "api_key"), key)

    def add_credential_key_reference(self, name: str, reference: str) -> None:
        """Store an env or command reference in place of a literal key."""
        self._validate_credential_name(name)
        try:
            self._parse_key_reference(reference)
        except (ConfigError, AttributeError, TypeError):
            raise ConfigError("Invalid credential reference; expected env:NAME or command:COMMAND") from None
        self.remove_value(("credentials", name, "api_key"))
        self.set_value(("credentials", name, "api_key_ref"), reference.strip())

    def set_credential_user(self, name: str, user: str) -> None:
        """Set the plain user associated with a named integration."""
        self._validate_credential_name(name)
        self.set_value(("credentials", name, "user"), user)

    def remove_credential_key(self, name: str) -> bool:
        """Remove key fields, retaining the credential if other fields remain."""
        self._validate_credential_name(name)
        credentials = self.load().get("credentials", {})
        entry = credentials.get(name) if isinstance(credentials, dict) else None
        if not isinstance(entry, dict):
            return False
        fields = ("api_key", "api_key_env", "api_key_ref")
        present = [field for field in fields if field in entry]
        for field in present:
            self.remove_value(("credentials", name, field))
        if present and not any(field not in fields for field in entry):
            self.remove_value(("credentials", name))
        return bool(present)

    def encrypt_credential_keys(self) -> list[str]:
        """Back up config and migrate plaintext integration keys to encrypted files."""
        from snodo.provider_key_files import encrypt, provider_file

        if not self.config_path.is_file():
            return []
        credentials = self.load().get("credentials", {})
        if not isinstance(credentials, dict):
            return []
        names = [name for name, data in credentials.items()
                 if isinstance(data, dict) and isinstance(data.get("api_key"), str)
                 and data["api_key"] and not data["api_key"].startswith("@keys/")]
        for name in names:
            self._validate_credential_name(name)
            if provider_file(f"credential.{name}").exists():
                raise ConfigError(f"Cannot encrypt credential '{name}': encrypted key file already exists")
        if not names:
            return []
        backup = self.config_path.with_name("config.yml.bak")
        suffix = 1
        while backup.exists():
            backup = self.config_path.with_name(f"config.yml.bak.{suffix}")
            suffix += 1
        shutil.copyfile(self.config_path, backup)
        backup.chmod(0o600)
        for name in names:
            try:
                encrypt(f"credential.{name}", credentials[name]["api_key"])
            except (OSError, ValueError):
                raise ConfigError(f"Cannot encrypt credential '{name}' (original config preserved)") from None
            self.set_value(("credentials", name, "api_key"), f"@keys/credential.{name}.key")
        return names

    def provider_uses_oauth(self, provider: str) -> bool:
        """Return whether a configured provider uses OAuth authentication."""
        config = self.get_providers().get(provider)
        return bool(config and getattr(config, "auth", "") == "chatgpt-oauth")

    @staticmethod
    def resolve_api_base(model: str) -> Optional[str]:
        """Return the API base URL for *model*'s provider, or ``None``.

        Checks the provider's ``base_url`` in the merged provider config.
        """
        provider = ConfigManager._provider_for_model(model)
        if provider is None:
            return None
        if provider == "snodo-cloud":
            from snodo.cloud_urls import resolve_cloud_urls

            base = resolve_cloud_urls(ConfigManager().load())["models"]["url"]
            if base is None:
                raise ValueError(
                    "snodo-cloud models require cloud.models_url on a custom deployment; "
                    "set it with `snodo cloud set-base-url --models-url <url>`."
                )
            return base
        pc = ConfigManager().get_providers().get(provider)
        if pc and pc.base_url:
            if ConfigManager._model_route(model, pc) == "anthropic":
                return re.sub(r"/v1/?$", "", pc.base_url.rstrip("/"))
            return pc.base_url
        return None

    @staticmethod
    def resolve_litellm_provider(model: str) -> Optional[str]:
        """Return the provider string litellm should route as for *model*."""
        provider_key = ConfigManager._provider_for_model(model)
        if not provider_key:
            return None
        if provider_key == "snodo-cloud":
            return "openai"
        pc = ConfigManager().get_providers().get(provider_key)
        if pc:
            route = ConfigManager._model_route(model, pc)
            if route:
                return route
        return provider_key

    @staticmethod
    def resolve_litellm_model(model: str) -> str:
        """Return the model string formatted for litellm completion.

        If a provider specifies a litellm_provider (e.g. litellm_provider="openai"
        for provider block "ollama"), formats model for LiteLLM routing. A model
        id that already carries that LiteLLM prefix is preserved, even when the
        local provider namespace differs (e.g. ``google/gemini/...``).
        """
        provider_key = ConfigManager._provider_for_model(model)
        if not provider_key:
            return model
        if provider_key == "snodo-cloud":
            return "openai/" + model[len("snodo-cloud/"):] if model.startswith("snodo-cloud/") else "openai/" + model
        pc = ConfigManager().get_providers().get(provider_key)
        if pc and (route := ConfigManager._model_route(model, pc)):
            if model.startswith(f"{provider_key}/"):
                raw_id = model[len(provider_key) + 1:]
            else:
                raw_id = model
            if raw_id.startswith(f"{route}/"):
                return raw_id
            return f"{route}/{raw_id}"
        # ``google`` is snodo's namespace for Google's Gemini API, whereas
        # LiteLLM routes Gemini models using the ``gemini/`` provider prefix.
        # Keep this mapping here (rather than relying on the provider block) so
        # user-defined google blocks need not repeat routing metadata.
        if provider_key == "google":
            raw_id = model[len("google/"):] if model.startswith("google/") else model
            return raw_id if raw_id.startswith("gemini/") else f"gemini/{raw_id}"
        return model

    @staticmethod
    def _model_route(model: str, provider: Any) -> str:
        """Return the first matching optional model route, else the provider default.

        ``getattr`` is intentional: older provider-like objects and test doubles
        need not implement this newer optional setting.
        """
        provider_key = ConfigManager._provider_for_model(model) or ""
        model_id = model[len(provider_key) + 1:] if model.startswith(f"{provider_key}/") else model
        for rule in getattr(provider, "model_routes", ()) or ():
            pattern = rule.get("match", "") if isinstance(rule, dict) else getattr(rule, "match", "")
            route = rule.get("litellm_provider", "") if isinstance(rule, dict) else getattr(rule, "litellm_provider", "")
            if isinstance(pattern, str) and isinstance(route, str) and pattern and route:
                if (fnmatchcase(model_id, pattern) if any(char in pattern for char in "*?[")
                        else model_id.startswith(pattern)):
                    return route
        return getattr(provider, "litellm_provider", "") or ""

    @staticmethod
    def resolve_extra_headers(model: str, task_id: Optional[str] = None) -> Optional[Dict[str, str]]:
        """Return extra headers configured for model's provider.

        Evaluates template variables like ``{task_id}`` in header values.
        """
        provider_key = ConfigManager._provider_for_model(model)
        if not provider_key:
            return None
        pc = ConfigManager().get_providers().get(provider_key)
        if not pc or not pc.extra_headers:
            return None
        tid = task_id or "unknown"
        headers = {}
        for k, v in pc.extra_headers.items():
            headers[k] = v.replace("{task_id}", tid)
        return headers or None

    @staticmethod
    def _provider_for_model(model: str) -> Optional[str]:
        """Return the provider (snodo config key) for a model string.

        Checks PROVIDER_MODEL_PREFIXES first, then configured provider block
        names (e.g. "ollama/llama3" → "ollama"), and falls back to litellm's
        get_llm_provider().
        """
        if not model:
            return None

        # 1. Match against PROVIDER_MODEL_PREFIXES
        for provider, prefixes in PROVIDER_MODEL_PREFIXES.items():
            for prefix in prefixes:
                if model.startswith(prefix):
                    return provider

        # 2. Check if model starts with a configured provider key + "/"
        providers = ConfigManager().get_providers()
        if "/" in model:
            prefix = model.split("/")[0]
            if prefix in providers:
                return prefix

        # 3. litellm.get_llm_provider()
        try:
            import litellm
            # litellm prints a 'Provider List' banner to stdout when it cannot
            # name a provider. Asking about a model snodo routes itself is the
            # normal case here, not an error worth printing — and this is the
            # earliest litellm call in a CLI run, so the flag has to be set here
            # or the banner escapes before any other site sets it.
            litellm.suppress_debug_info = True
            from litellm import get_llm_provider
            _model, provider_name, _, _ = get_llm_provider(model)
        except Exception:
            provider_name = None

        if provider_name:
            aliased = _PROVIDER_ALIASES.get(provider_name, provider_name)
            if aliased in providers:
                return aliased
            return provider_name

        return None

    @staticmethod
    def provider_for_model(model: str) -> Optional[str]:
        """Resolve the Snodo provider namespace for a model identifier."""
        return ConfigManager._provider_for_model(model)

    def save(self, config: dict) -> None:
        """Create or replace configuration atomically with secure permissions.

        Args:
            config: Configuration dict to save
        """
        self.config_dir.mkdir(parents=True, exist_ok=True)

        self._atomic_write(yaml.safe_dump(config, default_flow_style=False, sort_keys=False))

    def _atomic_write(self, text: str) -> None:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".config.yml.", dir=self.config_dir)
        try:
            os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
            with os.fdopen(fd, "w") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.config_path)
            os.chmod(self.config_path, stat.S_IRUSR | stat.S_IWUSR)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def set_value(self, path: tuple[str, ...], value: Any) -> None:
        """Edit one YAML value while retaining all unrelated source text."""
        self._edit_value(path, value=value)

    def remove_value(self, path: tuple[str, ...]) -> None:
        """Remove one YAML value while retaining all unrelated source text."""
        self._edit_value(path, remove=True)

    def _commit_edit(
        self,
        original: str,
        updated: str,
        path: tuple[str, ...],
        value: Any = None,
        remove: bool = False,
    ) -> None:
        target = ".".join(path)
        action = "remove" if remove else "set"
        message = f"Could not safely {action} {target}; config file was left unchanged"
        try:
            original_parsed = yaml.safe_load(original)
            parsed = yaml.safe_load(updated)
        except Exception:
            raise ConfigError(message) from None
        if original_parsed is None and not original.strip():
            original_parsed = {}
        if not isinstance(original_parsed, dict):
            raise ConfigError(message)
        expected = copy.deepcopy(original_parsed)
        cursor: Any = expected
        if remove:
            found = True
            for key in path[:-1]:
                if isinstance(cursor, dict) and key in cursor:
                    cursor = cursor[key]
                else:
                    found = False
                    break
            if found and isinstance(cursor, dict):
                cursor.pop(path[-1], None)
        else:
            for key in path[:-1]:
                if not isinstance(cursor, dict):
                    break
                if not isinstance(cursor.get(key), dict):
                    cursor[key] = {}
                cursor = cursor[key]
            if isinstance(cursor, dict):
                cursor[path[-1]] = value
        try:
            matches = yaml.safe_dump(parsed, sort_keys=True) == yaml.safe_dump(
                expected, sort_keys=True
            )
        except Exception:
            matches = False
        if not matches:
            raise ConfigError(message)
        self._atomic_write(updated)

    def _edit_value(self, path: tuple[str, ...], value: Any = None, remove: bool = False) -> None:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        text = self.config_path.read_text() if self.config_path.exists() else ""
        flow_updated = _edit_flow_yaml(text, path, value=value, remove=remove)
        if flow_updated is not None:
            self._commit_edit(text, flow_updated, path, value=value, remove=remove)
            return
        lines = text.splitlines(keepends=True)
        # Locate the requested mapping by indentation and exact YAML key.
        start, end, indent = 0, len(lines), -1
        for depth, key in enumerate(path):
            wanted_indent = 0 if depth == 0 else indent + 2
            found = None
            for index in range(start, end):
                line = lines[index]
                match = re.match(r"^( *)([^#\s][^:]*):(?:\s|$)", line)
                if match and len(match.group(1)) == wanted_indent and match.group(2).strip(" '\"\\") == key:
                    found = index
                    break
            if found is None:
                # Add absent path components at the end, serializing only the new value.
                if remove:
                    return
                addition: Any = value
                for component in reversed(path[depth:]):
                    addition = {component: addition}
                suffix = yaml.safe_dump(addition, default_flow_style=False, sort_keys=False)
                if depth == 0:
                    prefix = "" if not text or text.endswith("\n") else "\n"
                    updated = text + prefix + suffix
                else:
                    parent_line = lines[start - 1]
                    if parent_line.rstrip("\r\n").endswith(": {}"):
                        lines[start - 1] = parent_line.replace(": {}", ":", 1)
                    child_indent = " " * (indent + 2)
                    rendered = "".join(child_indent + line if line.strip() else line for line in suffix.splitlines(keepends=True))
                    insertion = end
                    prefix = "" if insertion == 0 or lines[insertion - 1].endswith("\n") else "\n"
                    lines[insertion:insertion] = [prefix + rendered]
                    updated = "".join(lines)
                self._commit_edit(text, updated, path, value=value)
                return
            indent = wanted_indent
            start = found + 1
            end = len(lines)
            for index in range(start, len(lines)):
                match = re.match(r"^( *)([^#\s].*?):(?:\s|$)", lines[index])
                if match and len(match.group(1)) <= indent:
                    end = index
                    break
            if depth == len(path) - 1:
                key_line = lines[found]
                if remove:
                    lines.pop(found)
                    # An emptied mapping becomes ``{}``; one that keeps other keys stays a block.
                    rest = next((ln for ln in lines[found:] if ln.strip() and not ln.lstrip().startswith("#")), "")
                    emptied = len(rest) - len(rest.lstrip(" ")) < indent
                    if emptied and found > 0 and re.match(r"^ *[^#\s][^:]*:\s*(?:#.*)?(?:\r?\n)?$", lines[found - 1]):
                        parent = lines[found - 1]
                        lines[found - 1] = parent.rstrip("\r\n") + " {}" + ("\n" if parent.endswith("\n") else "")
                else:
                    prefix = re.match(r"^ *[^:]+:\s*", key_line).group(0)
                    comment = ""
                    old_value = key_line[len(prefix):].rstrip("\r\n")
                    if " #" in old_value:
                        comment = " #" + old_value.split(" #", 1)[1]
                    rendered = _render_flow_value(value)
                    newline = "\n" if key_line.endswith("\n") else ""
                    lines[found] = f"{prefix}{rendered}{comment}{newline}"
                # Remove just the target line (and retain blank lines verbatim).
                self._commit_edit(text, "".join(lines), path, value=value, remove=remove)
                return

    def add_key(self, provider: str, key: str) -> None:
        """Store an API key for a provider.

        Args:
            provider: Provider name (e.g., "openai", "anthropic", "google")
            key: API key string
        """
        if not provider:
            raise ConfigError("Provider name cannot be empty")
        if not key:
            raise ConfigError("API key cannot be empty")

        self.set_value(("providers", provider, "api_key"), key)

    def add_key_reference(self, provider: str, reference: str) -> None:
        """Store a validated credential reference without resolving it."""
        if not provider:
            raise ConfigError("Provider name cannot be empty")
        self._parse_key_reference(reference)
        # A newly added reference must replace an existing literal key. Keep
        # api_key_env as the catalog default, but resolve references before it.
        self.remove_value(("providers", provider, "api_key"))
        self.set_value(("providers", provider, "api_key_ref"), reference.strip())

    def encrypt_provider_keys(self) -> list[str]:
        """Back up config, then migrate plaintext provider keys to local encrypted files."""
        from snodo.provider_key_files import encrypt, provider_file

        if not self.config_path.is_file():
            return []
        config = self.load()
        providers = config.get("providers", {})
        if not isinstance(providers, dict):
            return []
        names = [name for name, data in providers.items()
                 if isinstance(data, dict) and isinstance(data.get("api_key"), str)
                 and data["api_key"] and not data["api_key"].startswith("@keys/")]
        if not names:
            return []
        for name in names:
            try:
                path = provider_file(name)
            except ValueError as exc:
                raise ConfigError(f"Cannot encrypt provider '{name}': invalid provider name") from exc
            if path.exists():
                raise ConfigError(f"Cannot encrypt provider '{name}': encrypted key file already exists")

        backup = self.config_path.with_name("config.yml.bak")
        # Keep a copy of the original before modifying any credential files.
        suffix = 1
        while backup.exists():
            backup = self.config_path.with_name(f"config.yml.bak.{suffix}")
            suffix += 1
        shutil.copyfile(self.config_path, backup)
        backup.chmod(0o600)
        for name in names:
            try:
                encrypt(name, providers[name]["api_key"])
            except (OSError, ValueError) as exc:
                raise ConfigError(f"Cannot encrypt provider '{name}' (original config preserved)") from exc
            self.set_value(("providers", name, "api_key"), f"@keys/{name}.key")
        return names

    def get_key(self, provider: str) -> Optional[str]:
        """Get an API key for a provider.

        Args:
            provider: Provider name

        Returns:
            API key string, or None if not configured
        """
        return self.resolve_provider_key(provider, self.get_providers().get(provider))

    @staticmethod
    def resolve_provider_key(provider: str, pc: Optional[ProviderConfig]) -> Optional[str]:
        """Resolve a provider's configured key, then its env or named reference."""
        if pc and pc.api_key:
            if pc.api_key.startswith("@keys/"):
                from snodo.provider_key_files import decrypt, provider_file

                reference = pc.api_key
                name = reference.removeprefix("@keys/").removesuffix(".key")
                try:
                    if reference != f"@keys/{name}.key" or name != provider:
                        raise ValueError("Invalid provider key reference")
                    return decrypt(provider_file(name))
                except Exception:
                    raise ConfigError(f"Unable to decrypt API key for provider '{provider}' ({reference})") from None
            return pc.api_key
        if pc and pc.api_key_ref:
            return ConfigManager._resolve_key_reference(pc.api_key_ref)
        if pc and pc.api_key_env:
            return os.environ.get(pc.api_key_env) or None
        return None

    @staticmethod
    def _parse_key_reference(reference: str) -> tuple[str, str]:
        """Parse an env: or command: reference without resolving its value."""
        ref = reference.strip()
        scheme, separator, target = ref.partition(":")
        if not separator or scheme not in ("env", "command") or not target.strip():
            raise ConfigError(f"Invalid credential reference '{reference}'; expected env:NAME or command:COMMAND")
        if scheme == "env" and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", target.strip()):
            raise ConfigError(f"Invalid credential reference '{reference}'; expected env:NAME or command:COMMAND")
        if scheme == "command":
            try:
                if not shlex.split(target):
                    raise ValueError("empty command")
            except ValueError:
                raise ConfigError(f"Invalid credential reference '{reference}'; expected env:NAME or command:COMMAND") from None
        return scheme, target.strip()

    @staticmethod
    def _resolve_key_reference(reference: str) -> str:
        """Resolve a named credential reference without persisting its value."""
        scheme, target = ConfigManager._parse_key_reference(reference)

        if scheme == "env":
            value = os.environ.get(target)
            if value:
                return value
            raise ConfigError(f"Unable to resolve credential reference '{reference}'")

        if scheme == "command":
            try:
                argv = shlex.split(target)
                if not argv:
                    raise ValueError("empty command")
                result = subprocess.run(  # noqa: S603 - command is explicitly operator-configured
                    argv,
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                value = result.stdout.strip()
            except (OSError, ValueError, subprocess.SubprocessError):
                raise ConfigError(f"Unable to resolve credential reference '{reference}'") from None
            if value:
                return value

        raise ConfigError(f"Unable to resolve credential reference '{reference}'")

    def remove_key(self, provider: str) -> bool:
        """Remove an API key for a provider.

        Args:
            provider: Provider name

        Returns:
            True if key was removed, False if it didn't exist
        """
        config = self.load()
        providers_raw = config.get("providers", {})
        if isinstance(providers_raw, dict):
            entry = providers_raw.get(provider, {})
            if isinstance(entry, dict):
                fields = ("api_key", "api_key_env", "api_key_ref")
                present = [field for field in fields if field in entry]
                for field in present:
                    self.remove_value(("providers", provider, field))
                if present and provider in DEFAULT_PROVIDER_CATALOG:
                    # An explicit empty value prevents catalog credential
                    # inheritance while keeping the file readable by older versions.
                    self.set_value(("providers", provider, "api_key_env"), "")
                return bool(present)
        return False

    def get_key_for_model(self, model: str) -> Optional[str]:
        """Resolve the API key needed for a given model.

        Args:
            model: Model identifier (e.g., "claude-sonnet-4-20250514", "gpt-4o")

        Returns:
            API key string, or None if no matching key found
        """
        provider = self._provider_for_model(model)
        if provider is None:
            return None
        if provider == "snodo-cloud":
            if _cloud_model_credential_resolver is not None:
                return _cloud_model_credential_resolver(self.load())
            cloud = self.load().get("cloud", {})
            key = cloud.get("api_key") if isinstance(cloud, dict) else None
            return key.strip() or None if isinstance(key, str) else None
        if self.provider_uses_oauth(provider):
            if _chatgpt_oauth_credential_resolver is not None:
                _chatgpt_oauth_credential_resolver(provider)
            return None
        return self.get_key(provider)

    def provider_key_available(self, provider: str) -> bool:
        """Return whether the completion credential resolver has a key for a provider."""
        return bool(self.get_key_for_model(f"{provider}/"))

    def set_model(self, model: str) -> None:
        """Set the default model.

        Args:
            model: Model identifier
        """
        self.set_value(("model",), model)

    def get_model(self) -> str:
        """Get the configured default model.

        Returns:
            Model identifier
        """
        config = self.load()
        return config.get("default_model") or config.get("model", DEFAULT_MODEL)

    def get_coder_model(self) -> str:
        """Get the model used for coding work.

        Mirrors the engine's role-model chain: ``llm.coder.model`` overrides
        the top-level default, which in turn falls back to DEFAULT_MODEL.

        Returns:
            Model identifier
        """
        config = self.load()
        coder = config.get("llm", {}).get("coder", {})
        coder_model = coder.get("model") if isinstance(coder, dict) else None
        return coder_model or self.get_model()

    def get_engine_value(self, key: str, default: Any = None) -> Any:
        """Get an engine configuration value.

        Args:
            key: Engine config key (e.g., "max_subtask_depth")
            default: Default value if key not found

        Returns:
            Config value
        """
        config = self.load()
        return config.get("engine", {}).get(key, default)

    def set_engine_value(self, key: str, value: Any) -> None:
        """Set an engine configuration value.

        Args:
            key: Engine config key
            value: Value to set

        Raises:
            ValueError: If value fails validation
        """
        if key == "max_subtask_depth":
            if not isinstance(value, int) or value < 1 or value > 10:
                raise ValueError(f"max_subtask_depth must be an integer between 1 and 10, got {value}")
        elif key == "max_session_age_days":
            if not isinstance(value, int) or value < 1 or value > 365:
                raise ValueError(f"max_session_age_days must be an integer between 1 and 365, got {value}")
        elif key == "token_ttl_seconds":
            if not isinstance(value, int) or value < 60 or value > 86400:
                raise ValueError(f"token_ttl_seconds must be an integer between 60 and 86400, got {value}")

        self.set_value(("engine", key), value)

    def test_keys(self) -> Dict[str, str]:
        """Test all configured API keys via liteLLM.

        Returns:
            Dict of provider -> result status ("valid", "invalid", "untestable")
        """
        results = {}
        self.test_key_reasons = getattr(self, "test_key_reasons", {})
        providers = self.get_providers()

        for name, pc in providers.items():
            key = self.get_key(name)
            if not key:
                continue
            results[name] = self._test_single_key(name, key, pc)

        return results

    def _test_single_key(self, provider: str, key: str, pc: Optional[ProviderConfig] = None) -> str:
        """Test a single API key by making a minimal LLM call.

        Args:
            provider: Provider name
            key: API key to test
            pc: ProviderConfig with api_key_env and probe_model

        Returns:
            "valid", "invalid", or "untestable"
        """
        if pc is None:
            pc = self.get_providers().get(provider) or DEFAULT_PROVIDER_CATALOG.get(provider)

        if pc is None or not pc.probe_model:
            return "untestable"

        model = pc.probe_model

        if not pc.api_key_env and not pc.litellm_provider and not pc.base_url:
            return "untestable"

        try:
            from litellm import completion
        except (ImportError, Exception):
            return "untestable"

        try:
            kwargs: dict[str, Any] = {
                "model": ConfigManager.resolve_litellm_model(model),
                "messages": [{"role": "user", "content": "hi"}],
                "max_tokens": 1,
                "api_key": key,
            }
            api_base = ConfigManager.resolve_api_base(model) or pc.base_url
            if api_base:
                kwargs["api_base"] = api_base
            extra_headers = ConfigManager.resolve_extra_headers(model) or (pc.extra_headers if pc.extra_headers else None)
            if extra_headers:
                kwargs["extra_headers"] = extra_headers

            completion(**kwargs)
            return "valid"
        except Exception as exc:
            message = str(exc).lower()
            if any(term in message for term in ("auth", "api key", "unauthorized", "401", "403")):
                reason = "authentication"
            elif any(term in message for term in ("model", "404", "not found")):
                reason = "unknown model"
            elif any(term in message for term in ("connect", "timeout", "network", "unreachable", "dns")):
                reason = "unreachable"
            else:
                reason = "other"
            self.test_key_reasons = getattr(self, "test_key_reasons", {})
            self.test_key_reasons[provider] = reason
            return "invalid"

    @staticmethod
    def mask_key(key: str) -> str:
        """Mask an API key for display, showing only prefix and suffix.

        Args:
            key: Full API key

        Returns:
            Masked key (e.g., "sk-ab...xyz")
        """
        if len(key) <= 8:
            return key[:2] + "***"
        return key[:5] + "***" + key[-3:]
