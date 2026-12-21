"""Fetch a deployment's public discovery document without credentials."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from snodo.version import __version__

_MAX_RESPONSE_BYTES = 64 * 1024


class CloudDiscoveryError(RuntimeError):
    """A discovery request failed without exposing request or response data."""


def fetch_cloud_discovery(base_url: str, *, transport: httpx.BaseTransport | None = None) -> dict[str, Any]:
    """Fetch the JSON object at the deployment's discovery endpoint.

    The caller validates the base URL. A transport may be supplied for testing;
    the client itself is always freshly created and ignores environment proxies.
    """
    parts = urlsplit(base_url)
    if parts.username is not None or parts.password is not None:
        raise CloudDiscoveryError("Discovery URL must not contain credentials")
    path = parts.path.rstrip("/") + "/.well-known/snodo-configuration"
    url = urlunsplit((parts.scheme, parts.netloc, path, "", ""))
    try:
        with httpx.Client(
            transport=transport,
            timeout=10.0,
            follow_redirects=False,
            trust_env=False,
            headers={"User-Agent": f"snodo/{__version__}", "Accept": "application/json"},
        ) as client:
            with client.stream("GET", url) as response:
                status = response.status_code
                if 300 <= status < 400:
                    raise CloudDiscoveryError(f"Discovery redirect refused: HTTP {status}")
                if status == 404:
                    raise CloudDiscoveryError("Discovery document not found")
                if not 200 <= status < 300:
                    raise CloudDiscoveryError(f"Discovery request returned HTTP {status}")
                body = bytearray()
                for chunk in response.iter_bytes():
                    if len(body) + len(chunk) > _MAX_RESPONSE_BYTES:
                        raise CloudDiscoveryError("Discovery document exceeds 64 KiB")
                    body.extend(chunk)
    except httpx.RequestError:
        raise CloudDiscoveryError("Discovery request failed due to a network error or timeout") from None
    try:
        result = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        raise CloudDiscoveryError("Discovery document is not a JSON object") from None
    if not isinstance(result, dict):
        raise CloudDiscoveryError("Discovery document is not a JSON object")
    return result
