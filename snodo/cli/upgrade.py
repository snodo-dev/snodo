"""Run a trusted installer command after checking and confirming an upgrade."""

import subprocess
import sys
from collections.abc import Callable

from packaging.version import InvalidVersion, Version


def _run(command: str) -> int:
    # The caller supplies a trusted installer pipeline, which requires a shell.
    return subprocess.run(command, shell=True, check=False).returncode  # noqa: S602


def _confirm(prompt: str) -> bool:
    return input(prompt).strip().lower() in {"y", "yes"}


def run_upgrade(
    *,
    installed: str,
    latest: str | None,
    command: str,
    assume_yes: bool,
    is_tty: bool,
    run: Callable[[str], int] = _run,
    confirm: Callable[[str], bool] = _confirm,
) -> int:
    """Run the upgrade; command must be trusted, as it is executed by a shell.

    Callers must not pass untrusted or user-supplied shell commands.
    """
    if latest is None:
        print("Could not determine the latest snodo version.", file=sys.stderr)
        return 1
    try:
        latest_version = Version(latest)
        installed_version = Version(installed)
    except InvalidVersion:
        print("Could not compare snodo versions.", file=sys.stderr)
        return 1
    if latest_version.is_prerelease or latest_version <= installed_version:
        print(f"snodo {installed} is already up to date.")
        return 0
    if installed_version.local is not None:
        print(
            f"snodo {installed} runs from a source checkout; "
            "upgrading replaces it with the released version from PyPI."
        )
    if sys.platform == "win32":
        print("The installer needs a Unix shell.", file=sys.stderr)
        return 1
    if not assume_yes and not is_tty:
        print("Confirmation needs a terminal; use --yes to run the upgrade without asking.", file=sys.stderr)
        return 2

    print(f"Upgrade snodo {installed} to {latest}:")
    print(command)
    if not assume_yes and not confirm("Run it now? [y/N] "):
        print("Upgrade cancelled.")
        return 0
    return run(command)
