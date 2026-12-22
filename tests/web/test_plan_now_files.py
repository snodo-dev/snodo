from pathlib import Path

import pytest

from snodo.web.plan_now_files import owned_files


def write_spec(project: Path, spec: str, archive: bool = False) -> None:
    plans = "plans-archive" if archive else "plans"
    wave = project / ".snodo" / plans / "example" / "wave_1"
    wave.mkdir(parents=True, exist_ok=True)
    (wave / "task_task.md").write_text(spec, encoding="utf-8")


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("Files that may change (create the new ones): a.py, b.md.", ["a.py", "b.md"]),
        (
            "\nFiles that may change: `a.py` `dir\\b.md` (create the new ones).",
            ["a.py", "dir/b.md"],
        ),
        (
            "Files that may change: `a space.py`, nested/file.py.",
            ["a space.py", "nested/file.py"],
        ),
        ("No paths here\nFiles that may change: a.py", []),
        ("Files that may change: ../outside, /absolute, C:\\outside", []),
        (
            "Files that may change (create the new ones): a.py (new file), tests/a.py (new file).",
            ["a.py", "tests/a.py"],
        ),
        ("Other: a.py, b.py", []),
        (
            r"Files that may change: good.py, ../outside, /absolute, C:\outside, C:/outside, a/../../b, \\\\host\share, ok/file.py.",
            ["good.py", "ok/file.py"],
        ),
    ],
)
def test_spec_paths(tmp_path: Path, spec: str, expected: list[str]) -> None:
    write_spec(tmp_path, spec)
    assert owned_files(tmp_path, "example", "task") == expected


def test_missing_and_archived_specs(tmp_path: Path) -> None:
    assert owned_files(tmp_path, "example", "task") == []
    write_spec(tmp_path, "Files that may change: archived.py", archive=True)
    assert owned_files(tmp_path, "example", "missing") == []
    assert owned_files(tmp_path, "example", "task") == ["archived.py"]


def test_limit_after_dropping_unsafe_paths(tmp_path: Path) -> None:
    paths = [f"file{i}.py" for i in range(45)]
    write_spec(tmp_path, "Files that may change: ../outside, " + ", ".join(paths))
    assert owned_files(tmp_path, "example", "task") == paths[:40]


def test_symlink_outside_project_is_not_displayed(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    (project / "link").symlink_to(tmp_path, target_is_directory=True)
    write_spec(project, "Files that may change: link/outside.py, safe.py")
    assert owned_files(project, "example", "task") == ["safe.py"]


def test_reader_failure_does_not_raise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: object) -> None:
        raise OSError("unavailable")

    monkeypatch.setattr("snodo.web.plan_now_files.read_task_spec", fail)
    assert owned_files(tmp_path, "example", "task") == []
