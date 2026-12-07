#!/usr/bin/env python3
"""Run the workflow linter at the version pinned by CI."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path


def zizmor_version(workflow: str) -> str | None:
    """Return the version used by the named zizmor workflow step."""
    lines = workflow.splitlines()
    for index, line in enumerate(lines):
        if re.match(r"^\s*- name:\s*Lint workflows(?:\s*\(zizmor\))?\s*$", line):
            for step_line in lines[index + 1 :]:
                if re.match(r"^\s*- name:", step_line):
                    break
                match = re.search(r'uvx\s+["\']?zizmor@([^"\'\s]+)', step_line)
                if match:
                    return match.group(1)
            return None
    return None


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    workflow_path = root / ".github/workflows/ci.yml"
    try:
        version = zizmor_version(workflow_path.read_text(encoding="utf-8"))
    except OSError:
        version = None
    if version is None:
        print(f"Could not read zizmor version from {workflow_path}.", file=sys.stderr)
        return 1

    env = os.environ.copy()
    token = env.get("GH_TOKEN") or env.get("GITHUB_TOKEN")
    if not token:
        try:
            result = subprocess.run(["gh", "auth", "token"], cwd=root, capture_output=True, text=True, check=False)  # noqa: S607
        except OSError:
            result = None
        token = result.stdout.strip() if result and result.returncode == 0 else ""

    command = ["uvx", f"zizmor@{version}", "--format=github"]
    if token:
        env["GH_TOKEN"] = token
    else:
        command.append("--offline")
        print("GitHub token unavailable; online audits were skipped.")
    command.append(".")
    try:
        return subprocess.run(command, cwd=root, env=env, check=False).returncode  # noqa: S603
    except OSError as exc:
        print(f"Could not run zizmor: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
