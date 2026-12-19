"""Detect whether this machine has an opencode version the chat can use.

The orchestrator chat speaks the opencode 2.x HTTP API, so the dashboard must
know whether opencode is installed, which major version it reports, and whether
that version is supported before offering to start the chat. This module is
read-only: it resolves the binary and reuses the shared coder availability and
version helpers, starts no process beyond that one version probe, and never
raises. The resolved executable path stays on the immutable result for
server-side callers; the dashboard-safe mapping leaves it out.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
import shutil

from snodo.coders import availability
from snodo.coders.opencode_cli_adapter import OpenCodeCLIAdapter

_UNSUPPORTED_MESSAGE = (
    "The orchestrator chat needs opencode version 2 or later; "
    "the coder path is unaffected."
)
_UNREADABLE_MESSAGE = (
    "Could not read the opencode version. The orchestrator chat needs "
    "opencode version 2 or later; the coder path is unaffected."
)
_MAJOR = re.compile(r"(\d+)\.\d+")


@dataclass(frozen=True)
class ChatOpencodeStatus:
    """Immutable result of inspecting this machine for a chat-capable opencode."""

    found: bool
    version: str
    major: int | None
    supported: bool
    message: str
    path: str = ""

    def to_mapping(self) -> dict[str, object]:
        """Return a fresh dashboard-safe mapping that omits the executable path."""
        return {
            "found": self.found,
            "version": self.version,
            "major": self.major,
            "supported": self.supported,
            "message": self.message,
        }

    def dashboard_safe(self) -> dict[str, object]:
        """Alias for :meth:`to_mapping` for dashboard callers."""
        return self.to_mapping()

    def to_dict(self) -> dict[str, object]:
        """Alias for :meth:`to_mapping`."""
        return self.to_mapping()


def _parse_major(version_text: str) -> int | None:
    match = _MAJOR.search(version_text)
    return int(match.group(1)) if match else None


def _resolve_path(binary: str) -> str:
    try:
        return shutil.which(binary) or ""
    except Exception:  # noqa: BLE001 - a discovery helper must never raise
        return ""


def _read_version(path: str, version_args: tuple) -> str:
    try:
        raw = availability.read_binary_version(path, version_args)
    except Exception:  # noqa: BLE001 - a failed probe is an unreadable version
        return ""
    return raw.strip() if isinstance(raw, str) else ""


def detect_chat_opencode() -> ChatOpencodeStatus:
    """Inspect this machine for an opencode the orchestrator chat supports."""
    binary = OpenCodeCLIAdapter.binary
    install_hint = OpenCodeCLIAdapter.install_hint
    try:
        problem = availability.check_coder_available(OpenCodeCLIAdapter.coder_name)
    except Exception:  # noqa: BLE001 - a discovery helper must never raise
        problem = (binary, install_hint)
    if problem is not None:
        _, remediation = problem
        return ChatOpencodeStatus(
            found=False,
            version="",
            major=None,
            supported=False,
            message=remediation or install_hint,
            path="",
        )

    path = _resolve_path(binary)
    version = _read_version(path, OpenCodeCLIAdapter.version_args)
    major = _parse_major(version) if version else None
    supported = major is not None and major >= 2
    if supported:
        message = ""
    elif major is None:
        message = _UNREADABLE_MESSAGE
    else:
        message = _UNSUPPORTED_MESSAGE
    return ChatOpencodeStatus(
        found=True,
        version=version,
        major=major,
        supported=supported,
        message=message,
        path=path,
    )
