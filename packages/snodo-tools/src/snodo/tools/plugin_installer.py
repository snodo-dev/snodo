"""Build and run safe package-management commands for Snodo plugins."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

from snodo.tools.plugin_catalogue import get_plugin_by_distribution

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")


@dataclass(frozen=True, slots=True)
class InstallEnvironment:
    """The kind and Python executable for the running Snodo installation."""

    kind: str
    interpreter: str


def detect_install_environment(
    interpreter: str | os.PathLike[str] | None = None,
    *,
    environ: dict[str, str] | None = None,
) -> InstallEnvironment:
    """Detect uv tool, virtualenv, or other Python installation."""
    executable = str(interpreter or sys.executable)
    env = os.environ if environ is None else environ
    resolved = Path(executable).resolve()
    normalized = resolved.as_posix().lower()
    uv_tool_home = env.get("UV_TOOL_DIR")
    uv_tool = bool(uv_tool_home and Path(uv_tool_home).resolve() in resolved.parents)
    uv_tool = uv_tool or "/uv/tools/" in normalized or "/.local/share/uv/tools/" in normalized
    if uv_tool:
        kind = "uv-tool"
    elif env.get("VIRTUAL_ENV") or env.get("CONDA_PREFIX") or (interpreter is None and sys.prefix != sys.base_prefix):
        kind = "virtualenv"
    else:
        kind = "other"
    return InstallEnvironment(kind=kind, interpreter=executable)


def validate_distribution_name(distribution: str) -> str:
    """Validate and return a plain Python distribution name."""
    if not isinstance(distribution, str) or not _NAME.fullmatch(distribution):
        raise ValueError(
            "Invalid distribution name; use only letters, digits, dots, hyphens, and underscores."
        )
    return distribution


def _command_prefix(environment: InstallEnvironment, uv_available: bool) -> list[str]:
    if environment.kind == "uv-tool" and uv_available:
        return ["uv", "pip"]
    return [environment.interpreter, "-m", "pip"]


def _distribution_spec(distribution: str) -> str:
    validate_distribution_name(distribution)
    if get_plugin_by_distribution(distribution) is not None:
        return f"{distribution}=={version('snodo')}"
    return distribution


def build_install_args(
    distribution: str,
    environment: InstallEnvironment,
    *,
    uv_available: bool | None = None,
) -> list[str]:
    """Build install argv, pinning catalogue packages to Snodo's version."""
    has_uv = shutil.which("uv") is not None if uv_available is None else uv_available
    prefix = _command_prefix(environment, has_uv)
    if prefix[:2] == ["uv", "pip"]:
        prefix += ["install", "--python", environment.interpreter]
    else:
        prefix += ["install"]
    return [*prefix, _distribution_spec(distribution)]


def build_uninstall_args(
    distribution: str,
    environment: InstallEnvironment,
    *,
    uv_available: bool | None = None,
) -> list[str]:
    """Build uninstall argv for a validated distribution."""
    has_uv = shutil.which("uv") is not None if uv_available is None else uv_available
    prefix = _command_prefix(environment, has_uv)
    if prefix[:2] == ["uv", "pip"]:
        prefix += ["uninstall", "--python", environment.interpreter]
    else:
        prefix += ["uninstall"]
    return [*prefix, validate_distribution_name(distribution)]


def run_installer(
    args: Sequence[str],
    *,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> tuple[int, str]:
    """Run installer argv without a shell; return exit code and captured output."""
    result = runner(
        list(args),
        shell=False,
        capture_output=True,
        text=True,
        check=False,
    )
    output = result.stdout or ""
    if result.stderr:
        output += result.stderr
    return result.returncode, output
