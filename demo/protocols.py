"""Build and validate protocols for the demo fixture."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
from typing import Any

_ARMS = Path(__file__).resolve().parent / "arms"


def governed_protocol_text() -> str:
    """Return the checked-in governed demo arm protocol text."""
    return (_ARMS / "governed.yml").read_text(encoding="utf-8")


def bare_protocol_text() -> str:
    """Return the checked-in bare demo arm protocol text."""
    return (_ARMS / "bare.yml").read_text(encoding="utf-8")


def write_protocol(protocol_text: str, path: str | Path) -> Path:
    """Write protocol text to *path* and return the resulting path."""
    destination = Path(path)
    destination.write_text(protocol_text, encoding="utf-8")
    return destination


def validate_protocol(path: str | Path) -> tuple[bool | None, Any]:
    """Validate a protocol with Snodo, returning validity and CLI findings.

    ``None`` validity indicates that the Snodo executable is unavailable.
    """
    try:
        result = subprocess.run(  # noqa: S603
            ["snodo", "protocol", "validate", str(path), "--json"],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return None, {"unavailable": "snodo command is not available"}

    try:
        findings = json.loads(result.stdout)
    except json.JSONDecodeError:
        findings = result.stderr.strip() or result.stdout.strip()
    return result.returncode == 0, findings
