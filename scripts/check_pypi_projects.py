#!/usr/bin/env python
"""Check release distributions for unacknowledged new PyPI projects."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


def normalize_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def distribution_name(filename: str) -> str | None:
    """Extract the normalized project name from a wheel or sdist filename."""
    if filename.endswith(".whl"):
        name = filename.split("-", 1)[0]
    elif filename.endswith(".tar.gz"):
        name = filename.removesuffix(".tar.gz").rsplit("-", 1)[0]
    elif filename.endswith(".zip"):
        name = filename.removesuffix(".zip").rsplit("-", 1)[0]
    else:
        return None
    return normalize_name(name)


def read_acknowledged(path: Path) -> set[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return {normalize_name(line.strip()) for line in lines if line.strip() and not line.strip().startswith("#")}


def lookup_project(name: str) -> int:
    """Return the HTTP status of a PyPI project lookup."""
    try:
        with urlopen(f"https://pypi.org/pypi/{name}/json", timeout=10) as response:
            return response.status
    except HTTPError as exc:
        return exc.code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", default="dist", help="Directory containing release distributions.")
    parser.add_argument("--acknowledged", default="scripts/release_new_packages.txt", help="Acknowledged new projects file.")
    args = parser.parse_args(argv)

    dist = Path(args.dist)
    if not dist.is_dir():
        print(f"Distribution directory not found: {dist}")
        return 1
    names = {name for path in dist.iterdir() if path.is_file() and (name := distribution_name(path.name))}
    if not names:
        print(f"No distributions found in {dist}.")
        return 0
    try:
        acknowledged = read_acknowledged(Path(args.acknowledged))
    except OSError as exc:
        print(f"Cannot read acknowledged projects file: {exc}")
        return 1

    failed = False
    for name in sorted(names):
        try:
            status = lookup_project(name)
        except (URLError, OSError, TimeoutError) as exc:
            print(f"Warning: could not check PyPI project {name}: {exc}")
            continue
        if status == 404 and name not in acknowledged:
            print(
                f"PyPI has no project for {name}. Register a pending trusted publisher "
                "at PyPI first (repository snodo-dev/snodo, workflow release.yml), "
                f"then add its name to {args.acknowledged}."
            )
            failed = True
        elif status not in (200, 404):
            print(f"Warning: PyPI lookup for {name} returned HTTP {status}.")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
