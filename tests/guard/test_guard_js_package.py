"""Run the dependency-free JavaScript guard package tests."""

import subprocess
from pathlib import Path


PACKAGE_DIR = Path(__file__).resolve().parents[2] / "packages" / "snodo-guard"


def test_guard_package_node_tests_pass() -> None:
    """Run Node's built-in test runner and surface all output on failure."""
    result = subprocess.run(
        ["node", "--test", "test/*.test.ts"],
        cwd=PACKAGE_DIR,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        f"Node guard package tests failed with exit status {result.returncode}.\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
