"""Fetch one shared config from the snodo cloud with a cloud sign-in token.

This is a read-only client for ``GET <address>/<name>`` (or
``GET <address>/default``) on the person's own cloud account. Unlike sync
audit and liveness traffic, which use short-lived leases, this single
read-only endpoint on the app host accepts the OAuth access token directly as
a Bearer token. That exposure is limited to this HTTPS request: redirects are
refused, environment proxies are ignored, the response is bounded, and the
token is never logged or included in errors or the returned object.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

import httpx

from snodo.version import __version__

_MAX_RESPONSE_BYTES = 1024 * 1024
_TIMEOUT_SECONDS = 10.0


class CloudConfigError(RuntimeError):
    """A shared-config request failed without exposing credentials or response text."""


@dataclass(frozen=True)
class SharedConfig:
    """A shared config document fetched from the snodo cloud."""

    name: str
    is_default: bool
    updated_at: str
    document: dict[str, Any]


def _escape_name(name: str) -> str:
    # quote() leaves "." unescaped, but a dot can form "." or ".." path
    # segments, so encode it too to keep the name inside one path segment.
    return quote(name, safe="").replace(".", "%2E")


def _display_name(name: str, token: str) -> str:
    # The config name is caller-supplied; never let a name that happens to
    # contain the token smuggle it into an error message.
    return name.replace(token, "[redacted]") if token and token in name else name


def fetch_shared_config(
    address: str,
    token: str,
    name: str | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
) -> SharedConfig:
    """Fetch the default shared config, or one named config, from ``address``.

    The address already includes the config endpoint's path. A transport may
    be supplied for tests; the client itself is freshly created, ignores
    environment proxies and never follows redirects. Nothing is written to disk.
    """
    if name is not None and not name:
        raise CloudConfigError("Shared config name must not be empty")
    if not token or not token.strip():
        raise CloudConfigError("Not signed in to the snodo cloud; run `snodo cloud login`")

    parts = urlsplit(address)
    if parts.username is not None or parts.password is not None:
        raise CloudConfigError("Cloud config URL must not contain credentials")
    base_path = parts.path.rstrip("/")
    item = "default" if name is None else _escape_name(name)
    path = f"{base_path}/{item}" if base_path else f"/{item}"
    url = urlunsplit((parts.scheme, parts.netloc, path, "", ""))

    headers = {
        "User-Agent": f"snodo/{__version__}",
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
    }
    try:
        with httpx.Client(
            transport=transport,
            timeout=_TIMEOUT_SECONDS,
            follow_redirects=False,
            trust_env=False,
            headers=headers,
        ) as client:
            with client.stream("GET", url) as response:
                status = response.status_code
                if 300 <= status < 400:
                    raise CloudConfigError(f"Cloud config redirect refused: HTTP {status}")
                if status in (401, 403):
                    raise CloudConfigError(
                        "Not signed in to the snodo cloud or access was refused; run `snodo cloud login`"
                    )
                if status == 404:
                    if name is None:
                        raise CloudConfigError("No default shared config was found")
                    shown = _display_name(name, token)
                    raise CloudConfigError(f"Shared config {shown!r} was not found")
                if status != 200:
                    raise CloudConfigError(f"Cloud config request returned HTTP {status}")
                body = bytearray()
                for chunk in response.iter_bytes():
                    if len(body) + len(chunk) > _MAX_RESPONSE_BYTES:
                        raise CloudConfigError("Cloud config response exceeds 1 MiB")
                    body.extend(chunk)
    except httpx.RequestError:
        raise CloudConfigError("Cloud config request failed due to a network error or timeout") from None

    try:
        result = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        raise CloudConfigError("Cloud config response is not valid JSON") from None
    if not isinstance(result, dict):
        raise CloudConfigError("Cloud config response is not a JSON object")
    config = result.get("config")
    if not isinstance(config, dict):
        raise CloudConfigError("Cloud config response is missing the config object")
    if "document" not in config:
        raise CloudConfigError("Cloud config response is missing document")
    document = config["document"]
    if not isinstance(document, Mapping):
        raise CloudConfigError("Cloud config document is not a JSON object")

    raw_name = config.get("name")
    resolved_name = raw_name if isinstance(raw_name, str) and raw_name else ("default" if name is None else name)
    raw_is_default = config.get("is_default")
    is_default = raw_is_default if isinstance(raw_is_default, bool) else name is None
    raw_updated_at = config.get("updated_at")
    updated_at = raw_updated_at if isinstance(raw_updated_at, str) else ""
    return SharedConfig(
        name=resolved_name,
        is_default=is_default,
        updated_at=updated_at,
        document=dict(document),
    )
