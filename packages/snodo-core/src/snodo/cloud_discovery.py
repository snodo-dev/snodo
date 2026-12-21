"""Parse public cloud discovery data without fetching or validating URLs.

Callers supply the running version from ``snodo.version.__version__`` so this
core module stays independent of the application and its version lookup.
"""

from dataclasses import dataclass
import unicodedata

from packaging.version import InvalidVersion, Version

_URL_FIELDS = (
    "base_url", "oauth_metadata_url", "lease_url", "liveness_url", "models_url",
    "tunnel_api_url", "config_api_url",
)
_CONFIG_FIELDS = tuple(field for field in _URL_FIELDS if field != "config_api_url")


class DiscoveryError(ValueError):
    """A discovery document cannot be interpreted safely."""


@dataclass(frozen=True, slots=True)
class CloudDiscovery:
    """Checked discovery information; URLs are not syntax-validated here."""

    schema_version: int
    base_url: str | None
    oauth_metadata_url: str | None
    lease_url: str | None
    liveness_url: str | None
    models_url: str | None
    tunnel_api_url: str | None
    config_api_url: str | None
    min_client_version: str | None
    edition: str | None
    version: str | None
    client_is_older: bool

    def cloud_config(self) -> dict[str, str]:
        """Return offered settings; the writer must validate each URL."""
        return {key: value for key in _CONFIG_FIELDS if (value := getattr(self, key)) is not None}


def _display(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    return "".join(char for char in value if not unicodedata.category(char).startswith("C")).strip()[:40]


def parse_cloud_discovery(document: object, *, running_version: str | None = None) -> CloudDiscovery:
    """Parse a discovery object, comparing against the caller's running version.

    Missing or unrecognised running versions, including development versions,
    do not cause the client to be reported as older.
    """
    if not isinstance(document, dict):
        raise DiscoveryError("Discovery document must be an object")
    if "schema_version" not in document:
        raise DiscoveryError("Discovery document is missing schema_version")
    schema = document["schema_version"]
    if type(schema) is not int or schema != 1:
        raise DiscoveryError("This snodo understands schema 1; update snodo")

    urls = {}
    for field in _URL_FIELDS:
        if field not in document:
            urls[field] = None
        elif not isinstance(document[field], str) or not document[field]:
            raise DiscoveryError(f"Discovery field {field} must be a non-empty string")
        else:
            urls[field] = document[field]

    minimum = document.get("min_client_version")
    parsed_minimum = None
    if "min_client_version" in document:
        if not isinstance(minimum, str):
            raise DiscoveryError("Discovery field min_client_version must be a valid version")
        try:
            parsed_minimum = Version(minimum)
        except InvalidVersion:
            raise DiscoveryError("Discovery field min_client_version must be a valid version") from None

    older = False
    if parsed_minimum is not None and isinstance(running_version, str):
        try:
            running = Version(running_version)
            older = not running.is_devrelease and running < parsed_minimum
        except InvalidVersion:
            older = False
    return CloudDiscovery(
        schema_version=schema, **urls, min_client_version=minimum,
        edition=_display(document.get("edition")), version=_display(document.get("version")),
        client_is_older=older,
    )
