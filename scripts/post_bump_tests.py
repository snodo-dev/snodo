#!/usr/bin/env python3
"""Run the bounded set of tests sensitive to the bumped project version."""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path


POST_BUMP_TESTS = (
    "tests/web/test_packaging.py::test_web_server_dependencies_are_declared_without_other_changes",
    "tests/guard/test_guard_js_package.py::test_guard_package_node_tests_pass",
    "tests/scripts/test_guard_package_release.py",
    "tests/cli/test_banner.py::test_plain_wordmark_matches_design_and_current_version",
    "tests/cli/test_init_cmd.py::test_init_command_with_all_shipped_templates",
    "tests/cli/test_main.py::test_version_update_hint_is_suppressed_without_tty",
    "tests/cli/test_main.py::test_version_with_no_color_stays_plain_even_on_tty",
)

ROOT = Path(__file__).resolve().parent.parent


def _node_exists(node: ast.AST, names: list[str]) -> bool:
    if not names:
        return True
    target = names[0].split("[", 1)[0]
    for child in getattr(node, "body", ()):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and child.name == target:
            return _node_exists(child, names[1:])
    return False


def selection_exists(root: Path, selection: str) -> bool:
    """Return True when a selection's file and, if named, test node exist."""
    file_part, *node_parts = selection.split("::")
    path = root / file_part
    if not path.is_file():
        return False
    if not node_parts:
        return True
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return False
    return _node_exists(tree, node_parts)


def missing_selections(root: Path | None = None) -> list[str]:
    """Return the selections whose tests no longer exist under ``root``."""
    base = root or ROOT
    return [selection for selection in POST_BUMP_TESTS if not selection_exists(base, selection)]


def build_command() -> list[str]:
    """Build pytest's invocation for exactly the post-bump selection."""
    return [sys.executable, "-m", "pytest", *POST_BUMP_TESTS]


def main(root: Path | None = None) -> int:
    missing = missing_selections(root)
    if missing:
        for selection in missing:
            print(
                f"Post-bump test does not exist: {selection}. "
                "Update scripts/post_bump_tests.py before releasing.",
                flush=True,
            )
        return 1
    print(f"Running post-bump version-sensitive tests ({len(POST_BUMP_TESTS)} selections).", flush=True)
    result = subprocess.run(build_command(), check=False)  # noqa: S603
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
