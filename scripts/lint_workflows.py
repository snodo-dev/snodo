#!/usr/bin/env python3
"""Run the workflow linters at the versions pinned by CI."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path


def _step_version(workflow: str, step_name: str, package: str) -> str | None:
    """Return the version of *package* used by the named workflow step."""
    lines = workflow.splitlines()
    for index, line in enumerate(lines):
        if re.match(rf"^\s*- name:\s*{re.escape(step_name)}\s*$", line):
            for step_line in lines[index + 1 :]:
                if re.match(r"^\s*- name:", step_line):
                    break
                match = re.search(
                    rf'uvx\s+(?:--from\s+)?["\']?{re.escape(package)}@([^"\'\s]+)',
                    step_line,
                )
                if match:
                    return match.group(1)
            return None
    return None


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


def actionlint_version(workflow: str) -> str | None:
    """Return the version used by the named actionlint workflow step."""
    return _step_version(workflow, "Lint workflows (actionlint)", "actionlint-py")


def _run_tool(name: str, command: list[str], *, cwd: Path, env: dict[str, str]) -> int:
    """Run one linter, reporting a start failure under the tool's name."""
    try:
        return subprocess.run(command, cwd=cwd, env=env, check=False).returncode  # noqa: S603
    except OSError as exc:
        print(f"Could not run {name}: {exc}", file=sys.stderr)
        return 1


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    workflow_path = root / ".github/workflows/ci.yml"
    try:
        workflow = workflow_path.read_text(encoding="utf-8")
    except OSError:
        workflow = ""
    zizmor_pin = zizmor_version(workflow)
    if zizmor_pin is None:
        print(f"Could not read zizmor version from {workflow_path}.", file=sys.stderr)
        return 1
    actionlint_pin = actionlint_version(workflow)
    if actionlint_pin is None:
        print(f"Could not read actionlint version from {workflow_path}.", file=sys.stderr)
        return 1

    env = os.environ.copy()
    token = env.get("GH_TOKEN") or env.get("GITHUB_TOKEN")
    if not token:
        try:
            result = subprocess.run(["gh", "auth", "token"], cwd=root, capture_output=True, text=True, check=False)  # noqa: S607
        except OSError:
            result = None
        token = result.stdout.strip() if result and result.returncode == 0 else ""

    zizmor_env = env.copy()
    command = ["uvx", f"zizmor@{zizmor_pin}", "--format=github"]
    if token:
        zizmor_env["GH_TOKEN"] = token
    else:
        command.append("--offline")
        print("GitHub token unavailable; online audits were skipped.")
    command.append(".")
    status = _run_tool("zizmor", command, cwd=root, env=zizmor_env)

    # actionlint needs no token; do not hand it one even when the caller has one.
    actionlint_env = {
        key: value
        for key, value in env.items()
        if key not in ("GH_TOKEN", "GITHUB_TOKEN")
    }
    actionlint_command = [
        "uvx",
        "--from",
        f"actionlint-py@{actionlint_pin}",
        "actionlint",
        "-shellcheck=",
    ]
    actionlint_status = _run_tool(
        "actionlint", actionlint_command, cwd=root, env=actionlint_env
    )
    if status == 0:
        status = actionlint_status
    return status


if __name__ == "__main__":
    sys.exit(main())
