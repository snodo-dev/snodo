#!/usr/bin/env python3
"""Synchronize and validate the @snodo/guard release package."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tomllib
from pathlib import Path


def sync_version(root: Path, version: str) -> None:
    """Update only the package version field, preserving all other JSON data."""
    package_path = root / "packages/snodo-guard/package.json"
    package = json.loads(package_path.read_text(encoding="utf-8"))
    package["version"] = version
    package_path.write_text(json.dumps(package, indent=2) + "\n", encoding="utf-8")


def check_release(root: Path) -> list[str]:
    package_dir = root / "packages/snodo-guard"
    expected_version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    package = json.loads((package_dir / "package.json").read_text(encoding="utf-8"))
    errors = []
    if package.get("version") != expected_version:
        errors.append(f"@snodo/guard version {package.get('version')!r} does not match root version {expected_version!r}.")
    try:
        result = subprocess.run(["npm", "pack", "--dry-run", "--json"], cwd=package_dir, check=True, capture_output=True, text=True)  # noqa: S607
        actual = {item["path"] for item in json.loads(result.stdout)[0]["files"]}
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError, IndexError) as exc:
        errors.append(f"Could not verify npm pack --dry-run contents: {exc}.")
        return errors
    expected = {"package.json"}
    expected.update(name for name in ("LICENSE", "README.md") if (package_dir / name).is_file())
    dist = package_dir / "dist"
    if dist.is_dir():
        expected.update(p.relative_to(package_dir).as_posix() for p in dist.rglob("*") if p.is_file())
    if actual != expected:
        errors.append(f"npm pack --dry-run includes unexpected or missing files: expected {sorted(expected)}, got {sorted(actual)}.")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--sync", action="store_true")
    parser.add_argument("--version")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.sync:
        version = args.version or tomllib.loads((args.root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        sync_version(args.root, str(version))
    if args.check:
        errors = check_release(args.root)
        if errors:
            print("Guard package release check failed:\n" + "\n".join(f"- {error}" for error in errors))
            return 1
        print("Guard package release check passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
