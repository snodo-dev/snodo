"""Protocol helpers for Snodo's public cloud OAuth client."""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx

from snodo.cloud_urls import resolve_cloud_urls

USER_AGENT = "snodo/0.19.3"
_REQUIRED_ENDPOINTS = (
    "authorization_endpoint",
    "token_endpoint",
    "registration_endpoint",
    "jwks_uri",
)
CLOUD_CODE_REDIRECT_URI = "https://mcp-auth.snodo.dev/cli/code"


def _is_loopback(url: str) -> bool:
    try:
        return urlsplit(url).hostname in {"localhost", "127.0.0.1", "::1"}
    except ValueError:
        return False


def _allowed_url(url: str, allow_loopback: bool) -> bool:
    return url.startswith("https://") or (allow_loopback and url.startswith("http://") and _is_loopback(url))


class CloudOAuthError(RuntimeError):
    """Safe, credential-free OAuth protocol failure."""


@dataclass(frozen=True)
class OAuthMetadata:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str
    jwks_uri: str
    revocation_endpoint: str | None = None


def pkce_verifier() -> str:
    """Create an RFC 7636 verifier."""
    return secrets.token_urlsafe(64).rstrip("=")


def pkce_challenge(verifier: str) -> str:
    """Return the S256 challenge for a verifier."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def oauth_state() -> str:
    """Create an unpredictable OAuth state value."""
    return secrets.token_urlsafe(32)


class CloudOAuthClient:
    """Discover and communicate with the cloud OAuth authorization server.

    Inject ``httpx.Client`` (or a compatible client) to use a stub transport.
    The client owns no filesystem state and never logs response/request data.
    """

    def __init__(
        self,
        config: dict | None = None,
        *,
        http_client: Any | None = None,
        version: str = "0.19.3",
        hostname: str | None = None,
    ) -> None:
        self.metadata_url = resolve_cloud_urls(config or {})["oauth_metadata"]["url"]
        self.http = http_client or httpx.Client(timeout=15.0)
        self.user_agent = f"snodo/{version}"
        from snodo.infrastructure.cloud_credentials import cloud_device_name

        self.hostname = hostname or cloud_device_name()
        self.metadata: OAuthMetadata | None = None

    @property
    def headers(self) -> dict[str, str]:
        return {"User-Agent": self.user_agent, "X-Snodo-Device": self.hostname}

    def discover(self) -> OAuthMetadata:
        if self.metadata_url is None:
            raise CloudOAuthError("No cloud sign-in server is configured")
        allow_loopback = _is_loopback(self.metadata_url)
        if not _allowed_url(self.metadata_url, allow_loopback):
            raise CloudOAuthError("OAuth metadata URL must use HTTPS")
        payload = self._json_request("GET", self.metadata_url)
        values: dict[str, str] = {}
        for name in _REQUIRED_ENDPOINTS:
            value = payload.get(name)
            if not isinstance(value, str) or not value:
                raise CloudOAuthError(f"OAuth metadata is missing required endpoint: {name}")
            if not _allowed_url(value, allow_loopback):
                raise CloudOAuthError(f"OAuth metadata endpoint {name} must use HTTPS")
            values[name] = value
        issuer = payload.get("issuer", "")
        if not isinstance(issuer, str) or not _allowed_url(issuer, allow_loopback):
            raise CloudOAuthError("OAuth metadata issuer must use HTTPS")
        revocation_endpoint = payload.get("revocation_endpoint")
        if not isinstance(revocation_endpoint, str) or not _allowed_url(revocation_endpoint, allow_loopback):
            revocation_endpoint = None
        self.metadata = OAuthMetadata(issuer=issuer, revocation_endpoint=revocation_endpoint, **values)
        return self.metadata

    def code_redirect_uri(self) -> str:
        """Return the discovered sign-in server origin's pasted-code page."""
        if self.metadata is None:
            raise CloudOAuthError("OAuth metadata not discovered yet")
        endpoint = urlsplit(self.metadata.authorization_endpoint)
        return f"{endpoint.scheme}://{endpoint.netloc}/cli/code"

    def register_client(self, redirect_uri: str | None = None) -> str:
        metadata = self._require_metadata()
        payload = self._json_request(
            "POST",
            metadata.registration_endpoint,
            json={
                "client_name": self.client_name,
                "redirect_uris": [redirect_uri] if redirect_uri else ["http://localhost:*", self.code_redirect_uri()],
                "token_endpoint_auth_method": "none",
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
            },
        )
        client_id = payload.get("client_id")
        if not isinstance(client_id, str) or not client_id:
            raise CloudOAuthError("OAuth client registration response has no client_id")
        return client_id

    @property
    def client_name(self) -> str:
        """Consent-screen name identifying this machine."""
        return f"snodo CLI ({self.hostname})"

    def authorization_url(
        self,
        client_id: str,
        redirect_uri: str,
        verifier: str,
        state: str,
    ) -> str:
        metadata = self._require_metadata()
        query = urlencode(
            {
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "scope": "cli",
                "state": state,
                "code_challenge": pkce_challenge(verifier),
                "code_challenge_method": "S256",
            }
        )
        return f"{metadata.authorization_endpoint}?{query}"

    def exchange_code(self, client_id: str, code: str, redirect_uri: str, verifier: str) -> dict:
        metadata = self._require_metadata()
        return self._token_request(
            metadata.token_endpoint,
            {
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            },
        )

    def refresh(self, client_id: str, refresh_token: str) -> dict:
        metadata = self._require_metadata()
        return self._token_request(
            metadata.token_endpoint,
            {"grant_type": "refresh_token", "client_id": client_id, "refresh_token": refresh_token},
        )

    def revoke(self, client_id: str, refresh_token: str) -> None:
        """Revoke a refresh token when discovery advertises a revocation endpoint."""
        metadata = self._require_metadata()
        if metadata.revocation_endpoint is None:
            return
        try:
            response = self.http.post(
                metadata.revocation_endpoint,
                data={"token": refresh_token, "token_type_hint": "refresh_token", "client_id": client_id},
                headers=self.headers,
            )
            if not 200 <= response.status_code < 300:
                raise CloudOAuthError(f"OAuth revocation endpoint returned HTTP {response.status_code}")
        except CloudOAuthError:
            raise
        except Exception:
            raise CloudOAuthError("OAuth revocation request failed due to a network error") from None

    def _token_request(self, endpoint: str, data: dict[str, str]) -> dict:
        try:
            response = self.http.post(endpoint, data=data, headers=self.headers)
            return self._decode_response(response)
        except CloudOAuthError:
            raise
        except Exception:
            raise CloudOAuthError("OAuth token request failed due to a network error") from None

    def _json_request(self, method: str, url: str, **kwargs: Any) -> dict:
        try:
            response = self.http.request(method, url, headers=self.headers, **kwargs)
            return self._decode_response(response)
        except CloudOAuthError:
            raise
        except Exception:
            raise CloudOAuthError("OAuth request failed due to a network error") from None

    @staticmethod
    def _decode_response(response: Any) -> dict:
        if not 200 <= response.status_code < 300:
            try:
                payload = response.json()
                error = payload.get("error") if isinstance(payload, dict) else None
            except Exception:
                error = None
            if isinstance(error, str) and error.replace("_", "").isalnum():
                raise CloudOAuthError(f"OAuth error {error}")
            raise CloudOAuthError(f"OAuth endpoint returned HTTP {response.status_code}")
        try:
            payload = response.json()
        except Exception:
            raise CloudOAuthError("OAuth endpoint returned invalid JSON") from None
        if not isinstance(payload, dict):
            raise CloudOAuthError("OAuth endpoint returned an invalid response")
        return payload

    def _require_metadata(self) -> OAuthMetadata:
        if self.metadata is None:
            return self.discover()
        return self.metadata
