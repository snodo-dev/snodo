"""Tests for the release checks that run after the version bump."""

from __future__ import annotations

from pathlib import Path

from scripts import post_bump_tests

ROOT = Path(__file__).resolve().parents[2]
MAKEFILE = ROOT / "Makefile"
CHANGELOG = ROOT / "CHANGELOG.md"

CHECK_SCRIPTS = (
    "scripts/post_bump_tests.py",
    "scripts/lint_workflows.py",
    "scripts/check_action_pins.py",
)


def _release_recipe_logical_lines() -> list[str]:
    text = MAKEFILE.read_text(encoding="utf-8")
    start = text.index("\nrelease:\n") + len("\nrelease:\n")
    logical: list[str] = []
    current: list[str] = []
    for raw in text[start:].splitlines():
        if not raw.startswith("\t"):
            break
        current.append(raw[1:])
        if not raw.endswith("\\"):
            logical.append("\n".join(current))
            current = []
    if current:
        logical.append("\n".join(current))
    return logical


def _line_with(fragment: str) -> str:
    matches = [line for line in _release_recipe_logical_lines() if fragment in line]
    assert len(matches) == 1, f"expected one release recipe line containing {fragment!r}"
    return matches[0]


def test_three_release_checks_stand_between_version_check_and_commit() -> None:
    text = MAKEFILE.read_text(encoding="utf-8")
    version_check = text.index("scripts/check_release_version.py")
    commit = text.index('git commit -m "release: v$$V"')

    positions = [text.index(script) for script in CHECK_SCRIPTS]
    assert version_check < min(positions)
    assert max(positions) < commit
    assert positions == sorted(positions)


def test_each_release_check_failure_ends_the_recipe() -> None:
    for script in CHECK_SCRIPTS:
        line = _line_with(script)
        assert "|| {" in line
        assert "exit 1;" in line
        assert line.index(script) < line.index("|| {") < line.index("exit 1;")


def test_failed_release_check_names_check_and_recovery() -> None:
    version_line = _line_with("scripts/check_release_version.py")
    recovery = "The version bump is uncommitted — nothing has been tagged or pushed."
    discard = "or discard the bump (git checkout -- pyproject.toml packages/*/pyproject.toml uv.lock)"
    assert recovery in version_line
    assert discard in version_line

    for name, script in (
        ("Post-bump tests", "scripts/post_bump_tests.py"),
        ("Workflow lint", "scripts/lint_workflows.py"),
        ("Action pin check", "scripts/check_action_pins.py"),
    ):
        line = _line_with(script)
        assert f"{name} failed" in line
        assert recovery in line
        assert discard in line


def test_every_named_post_bump_test_exists() -> None:
    assert post_bump_tests.missing_selections(ROOT) == []


def test_missing_post_bump_test_fails_before_running_pytest(tmp_path, monkeypatch, capsys) -> None:
    missing = "tests/scripts/test_gone.py::test_gone"
    monkeypatch.setattr(post_bump_tests, "POST_BUMP_TESTS", (missing,))

    def unexpected_run(*args, **kwargs):
        raise AssertionError("pytest must not run when a named test is missing")

    monkeypatch.setattr(post_bump_tests.subprocess, "run", unexpected_run)

    assert post_bump_tests.main(root=tmp_path) == 1
    out = capsys.readouterr().out
    assert missing in out
    assert "does not exist" in out


def test_missing_test_node_in_existing_file_is_detected(tmp_path) -> None:
    test_file = tmp_path / "tests" / "test_example.py"
    test_file.parent.mkdir(parents=True)
    test_file.write_text("def test_present():\n    pass\n", encoding="utf-8")

    assert post_bump_tests.selection_exists(tmp_path, "tests/test_example.py::test_present")
    assert not post_bump_tests.selection_exists(tmp_path, "tests/test_example.py::test_absent")


def test_changelog_records_the_fix_under_unreleased_fixed() -> None:
    text = CHANGELOG.read_text(encoding="utf-8")
    unreleased = text.index("## [Unreleased]")
    fixed = text.index("### Fixed", unreleased)
    next_section = text.find("\n## ", fixed)
    section = text[fixed : next_section if next_section != -1 else len(text)]
    matching = [line for line in section.splitlines() if line.startswith("- ") and line.endswith("Fixes #1518.")]
    assert len(matching) == 1
