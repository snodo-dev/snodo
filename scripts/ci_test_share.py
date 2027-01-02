#!/usr/bin/env python3
"""Assign every pytest test file to one deterministic CI share.

The workflow uses this module as the source of truth for the number of shares.
Paths are discovered below ``tests/`` using pytest's two default filename
patterns. Within the regular and end-to-end groups, paths are ordered by a
SHA-256 digest of their repository-relative POSIX path and then dealt
round-robin. Thus the result is independent of filesystem and input ordering,
and the slow end-to-end files are spread across all shares.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
from collections.abc import Iterable
from pathlib import Path

SHARE_COUNT = 4


def discover_test_files(root: Path) -> list[str]:
    """Return repository-relative test paths, sorted by their POSIX spelling."""
    tests_dir = root / "tests"
    if not tests_dir.is_dir():
        return []
    return sorted(
        path.relative_to(root).as_posix()
        for path in tests_dir.rglob("*")
        if path.is_file()
        and (
            fnmatch.fnmatchcase(path.name, "test_*.py")
            or fnmatch.fnmatchcase(path.name, "*_test.py")
        )
    )


def _path_order(path: str) -> tuple[str, str]:
    """Order paths by a stable digest, with the path as a collision tie-breaker."""
    digest = hashlib.sha256(path.encode("utf-8")).hexdigest()
    return digest, path


def partition_test_files(
    paths: Iterable[str], share_count: int = SHARE_COUNT
) -> list[list[str]]:
    """Partition paths into balanced, deterministic shares.

    End-to-end files are dealt separately so that they cannot accumulate in one
    share merely because of their names or location. The returned buckets and
    their contents are sorted, making repeated calls and input permutations
    produce exactly the same result.
    """
    if share_count < 1:
        raise ValueError("share_count must be at least one")

    paths = list(paths)
    if len(paths) != len(set(paths)):
        raise ValueError("a test file cannot occur more than once")

    buckets: list[list[str]] = [[] for _ in range(share_count)]
    groups = (
        [path for path in paths if path.startswith("tests/e2e/")],
        [path for path in paths if not path.startswith("tests/e2e/")],
    )
    for group in groups:
        for index, path in enumerate(sorted(group, key=_path_order)):
            buckets[index % share_count].append(path)
    return [sorted(bucket) for bucket in buckets]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("."),
        help="repository root containing tests/ (default: current directory)",
    )
    parser.add_argument(
        "--share",
        type=int,
        help="print only the zero-based share with this index",
    )
    parser.add_argument(
        "--share-count",
        action="store_true",
        help="print the number of shares",
    )
    parser.add_argument(
        "--list-shares",
        action="store_true",
        help="print all zero-based share indices separated by spaces",
    )
    parser.add_argument(
        "--matrix",
        action="store_true",
        help="print the share indices as a JSON matrix",
    )
    args = parser.parse_args(argv)

    modes = sum((args.share_count, args.list_shares, args.matrix))
    if args.share is not None:
        modes += 1
    if modes > 1:
        parser.error("choose only one output mode")
    if modes == 0:
        parser.error("choose --share, --share-count, --list-shares, or --matrix")

    if args.share_count:
        print(SHARE_COUNT)
        return 0
    if args.list_shares:
        print(" ".join(str(index) for index in range(SHARE_COUNT)))
        return 0
    if args.matrix:
        print(json.dumps(list(range(SHARE_COUNT)), separators=(",", ":")))
        return 0

    if not 0 <= args.share < SHARE_COUNT:
        parser.error(f"--share must be between 0 and {SHARE_COUNT - 1}")
    shares = partition_test_files(discover_test_files(args.root))
    for path in shares[args.share]:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
