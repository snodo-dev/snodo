#!/usr/bin/env python3
"""Verify that every GitHub Action pinned to a commit SHA exists upstream."""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

PIN_RE = re.compile(r"\buses:\s*['\"]?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)@([0-9a-fA-F]{40})\b")
USES_RE = re.compile(r"\buses:\s*['\"]?([^\s'\"#]+)")


@dataclass(frozen=True)
class Pin:
    file: Path
    line: int
    repository: str
    sha: str


def collect_pins(root: Path) -> tuple[list[Pin], int]:
    files = sorted((root / ".github/workflows").glob("*.yml"))
    action_file = root / "action.yml"
    if action_file.is_file():
        files.append(action_file)
    pins: list[Pin] = []
    skipped = 0
    for path in files:
        for number, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            match = PIN_RE.search(text)
            if match:
                pins.append(Pin(path.relative_to(root), number, match.group(1), match.group(2).lower()))
            elif USES_RE.search(text):
                skipped += 1
    return pins, skipped


def verify_repository(repository: str, shas: set[str]) -> set[str]:
    """Return unresolved SHAs; raise RuntimeError if git/network verification fails."""
    url = f"https://github.com/{repository}.git"
    listing = subprocess.run(["git", "ls-remote", url], check=True, capture_output=True, text=True)  # noqa: S603, S607
    refs = {line.split()[0].lower() for line in listing.stdout.splitlines() if line.split()}
    unresolved = shas - refs
    if not unresolved:
        return set()
    with tempfile.TemporaryDirectory(prefix="check-action-pins-") as temporary:
        subprocess.run(["git", "init", "--quiet", temporary], check=True, capture_output=True, text=True)  # noqa: S603, S607
        for sha in sorted(unresolved):
            result = subprocess.run(  # noqa: S603
                ["git", "-C", temporary, "fetch", "--quiet", "--depth=1", url, sha],  # noqa: S603, S607
                check=False, capture_output=True, text=True,  # noqa: S603, S607
            )
            if result.returncode == 0:
                unresolved.remove(sha)
            elif "not our ref" not in result.stderr.lower() and "couldn't find remote ref" not in result.stderr.lower():
                raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
    return unresolved


def check(root: Path) -> tuple[list[str], int, str | None]:
    pins, skipped = collect_pins(root)
    grouped: dict[str, set[str]] = defaultdict(set)
    for pin in pins:
        grouped[pin.repository].add(pin.sha)
    missing: set[tuple[str, str]] = set()
    try:
        for repository, shas in grouped.items():
            missing.update((repository, sha) for sha in verify_repository(repository, shas))
    except (OSError, subprocess.CalledProcessError) as exc:
        return [], skipped, f"Action pin check could not run: git/network verification failed: {exc}"
    errors = [
        f"{pin.file}:{pin.line}: unresolved action pin {pin.repository}@{pin.sha}"
        for pin in pins if (pin.repository, pin.sha) in missing
    ]
    return errors, skipped, None


def main() -> int:
    root = Path.cwd()
    errors, skipped, failure = check(root)
    if failure:
        print(failure, file=sys.stderr)
        return 1
    for error in errors:
        print(error, file=sys.stderr)
    print(f"Skipped {skipped} non-SHA-pinned action reference(s).")
    if errors:
        print(f"Action pin check failed: {len(errors)} unresolved pin(s).", file=sys.stderr)
        return 1
    print("Action pin check passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
