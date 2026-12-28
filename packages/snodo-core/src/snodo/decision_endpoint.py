"""Find the Jev address, model id and key of a configured provider.

The lookup is pure: it reads the user configuration and resolves the
provider's key, but sends no request.  The returned object keeps the key and
header values out of its repr, and error messages name only the provider.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from snodo.config import ConfigError, ConfigManager, ProviderConfig


class DecisionEndpointError(ConfigError, ValueError):
    """A configured provider cannot be used to ask Jev questions."""


DecisionError = DecisionEndpointError


@dataclass(frozen=True, slots=True)
class DecisionEndpoint:
    """The address, model id, key and extra headers for one provider."""

    address: str
    model: str
    key: str = field(repr=False)
    extra_headers: dict[str, str] = field(default_factory=dict, repr=False)

    def __repr__(self) -> str:
        return f"DecisionEndpoint(address={self.address!r}, model={self.model!r})"

    @property
    def url(self) -> str:
        """Alias for ``address``."""
        return self.address

    @property
    def model_id(self) -> str:
        """Alias for ``model``."""
        return self.model

    @property
    def api_key(self) -> str:
        """Alias for ``key``."""
        return self.key

    @property
    def headers(self) -> dict[str, str]:
        """Alias for ``extra_headers``."""
        return self.extra_headers


def _invalid(provider: str) -> DecisionEndpointError:
    return DecisionEndpointError(
        f"Provider '{provider}' has an invalid decision address; "
        "use HTTPS, or HTTP only for a loopback host, with no credentials, query or fragment."
    )


def _is_loopback(hostname: str) -> bool:
    host = hostname.rstrip(".").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _checked_address(provider: str, address: str) -> str:
    if any(char.isspace() or ord(char) < 32 for char in address):
        raise _invalid(provider)
    if "?" in address or "#" in address:
        raise _invalid(provider)
    try:
        parsed = urlsplit(address)
        _ = parsed.port
    except ValueError:
        raise _invalid(provider) from None
    if "@" in parsed.netloc:
        raise _invalid(provider)
    hostname = parsed.hostname or ""
    if not hostname or parsed.username is not None or parsed.password is not None:
        raise _invalid(provider)
    scheme = parsed.scheme.lower()
    if scheme == "https":
        pass
    elif scheme == "http" and _is_loopback(hostname):
        pass
    else:
        raise _invalid(provider)
    return address


def _decision_address(provider: ProviderConfig) -> str:
    decision_url = (provider.decision_url or "").strip()
    if decision_url:
        return decision_url.rstrip("/")
    base_url = (provider.base_url or "").strip()
    if not base_url:
        return ""
    base = base_url.rstrip("/")
    if base.endswith("/v1"):
        return f"{base}/systemone"
    return f"{base}/v1/systemone"


def resolve_decision_endpoint(model: str) -> DecisionEndpoint:
    """Return the Jev endpoint for a ``<provider>/<model id>`` value.

    Raises ``DecisionEndpointError`` with a message naming the provider when
    the provider is unknown, uses ChatGPT sign-in, has no address or key, or
    has an address that is refused.
    """
    if not isinstance(model, str):
        raise DecisionEndpointError("Model must be written as <provider>/<model id>")
    provider, separator, model_id = model.partition("/")
    if not separator or not provider or not model_id:
        raise DecisionEndpointError("Model must be written as <provider>/<model id>")

    try:
        manager = ConfigManager()
        providers = manager.get_providers()
    except ConfigError:
        raise DecisionEndpointError(
            f"Provider '{provider}' configuration could not be read"
        ) from None

    provider_config = providers.get(provider)
    if provider_config is None:
        raise DecisionEndpointError(f"Unknown provider '{provider}'")
    if getattr(provider_config, "auth", "") == "chatgpt-oauth":
        raise DecisionEndpointError(
            f"Provider '{provider}' uses auth: chatgpt-oauth and cannot answer Jev questions"
        )

    address = _decision_address(provider_config)
    if not address:
        raise DecisionEndpointError(f"Provider '{provider}' has no decision address")
    address = _checked_address(provider, address)

    try:
        key = manager.get_key_for_model(f"{provider}/")
    except ConfigError:
        raise DecisionEndpointError(
            f"Provider '{provider}' API key could not be resolved"
        ) from None
    if not key:
        raise DecisionEndpointError(f"Provider '{provider}' has no API key")

    headers = {
        str(name): str(value)
        for name, value in (provider_config.extra_headers or {}).items()
    }
    return DecisionEndpoint(
        address=address,
        model=model_id,
        key=key,
        extra_headers=headers,
    )


decision_endpoint = resolve_decision_endpoint
