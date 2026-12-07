#!/usr/bin/env python3
"""Run the bounded set of tests sensitive to the bumped project version."""
from __future__ import annotations

import subprocess
import sys


POST_BUMP_TESTS = (
    "tests/web/test_packaging.py::test_web_server_dependencies_are_declared_without_other_changes",
    "tests/guard/test_guard_js_package.py::test_guard_package_node_tests_pass",
    "tests/scripts/test_guard_package_release.py",
    "tests/cli/test_banner.py::test_plain_wordmark_matches_design_and_current_version",
    "tests/cli/test_init_cmd.py::test_init_command_with_all_shipped_templates",
    "tests/cli/test_main.py::test_version_update_hint_is_suppressed_without_tty",
    "tests/cli/test_main.py::test_version_with_no_color_stays_plain_even_on_tty",
)


def build_command() -> list[str]:
    """Build pytest's invocation for exactly the post-bump selection."""
    return [sys.executable, "-m", "pytest", *POST_BUMP_TESTS]


def main() -> int:
    print(f"Running post-bump version-sensitive tests ({len(POST_BUMP_TESTS)} selections).", flush=True)
    result = subprocess.run(build_command(), check=False)  # noqa: S603
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
