"""Deterministic, complete partitioning for the CI test matrix."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from scripts.ci_test_share import (
    SHARE_COUNT,
    discover_test_files,
    partition_test_files,
)

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci_test_share.py"


def test_every_repository_test_file_is_in_exactly_one_share():
    files = discover_test_files(ROOT)
    assert files, "the repository test suite must not be empty"

    shares = partition_test_files(files)
    assigned = [path for share in shares for path in share]

    assert len(shares) == SHARE_COUNT == 4
    assert sorted(assigned) == files
    assert len(assigned) == len(set(assigned))


def test_a_new_test_file_gets_a_share_without_losing_existing_files():
    original = ["tests/test_a.py", "tests/e2e/test_slow.py"]
    updated = [*original, "tests/test_new.py"]

    shares = partition_test_files(updated)
    assigned = [path for share in shares for path in share]

    assert sorted(assigned) == sorted(updated)
    assert assigned.count("tests/test_new.py") == 1
    assert all(path in assigned for path in original)


def test_same_files_have_the_same_shares_regardless_of_input_order():
    files = [
        "tests/test_z.py",
        "tests/e2e/test_slow.py",
        "tests/nested/test_a.py",
        "tests/other_test.py",
    ]

    expected = partition_test_files(files)
    assert partition_test_files(list(reversed(files))) == expected
    assert partition_test_files(files) == expected


def test_end_to_end_files_are_spread_over_the_shares():
    files = [f"tests/e2e/test_slow_{index}.py" for index in range(8)]

    shares = partition_test_files(files)

    assert all(
        any(path.startswith("tests/e2e/") for path in share) for share in shares
    )


def test_cli_exposes_the_matrix_and_one_share(tmp_path):
    tests = tmp_path / "tests"
    (tests / "e2e").mkdir(parents=True)
    (tests / "test_unit.py").write_text("", encoding="utf-8")
    (tests / "e2e" / "test_slow.py").write_text("", encoding="utf-8")
    (tests / "not_a_test.py").write_text("", encoding="utf-8")

    matrix = subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(tmp_path), "--matrix"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert json.loads(matrix.stdout) == [0, 1, 2, 3]

    selected = subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(tmp_path), "--share", "0"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert selected.stdout.splitlines() == partition_test_files(
        ["tests/test_unit.py", "tests/e2e/test_slow.py"]
    )[0]
