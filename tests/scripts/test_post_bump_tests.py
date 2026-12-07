from __future__ import annotations

import subprocess
from pathlib import Path

from scripts import post_bump_tests


def test_every_selected_test_path_exists() -> None:
    root = Path(__file__).resolve().parents[2]
    assert all((root / selection.split("::", 1)[0]).is_file() for selection in post_bump_tests.POST_BUMP_TESTS)


def test_command_names_exactly_the_selection() -> None:
    command = post_bump_tests.build_command()
    assert command[:3] == [post_bump_tests.sys.executable, "-m", "pytest"]
    assert command[3:] == list(post_bump_tests.POST_BUMP_TESTS)


def test_main_passes_through_pytest_status(monkeypatch) -> None:
    completed = subprocess.CompletedProcess(args=[], returncode=7)
    monkeypatch.setattr(post_bump_tests.subprocess, "run", lambda command, check: completed)
    assert post_bump_tests.main() == 7
