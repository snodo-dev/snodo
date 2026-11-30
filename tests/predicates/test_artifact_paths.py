"""Tests for filtering engine markers from predicate artifacts."""

from snodo.predicates.base import artifact_file_paths


def test_removes_each_engine_marker_spelling():
    assert artifact_file_paths([
        "git_commit",
        "git_error: failed to commit",
        "code_generated_for_task-123",
    ]) == []


def test_keeps_real_paths_in_order_and_strips_whitespace():
    assert artifact_file_paths([" src/a.py ", "tests/test_a.py", " docs/readme.md "]) == [
        "src/a.py",
        "tests/test_a.py",
        "docs/readme.md",
    ]


def test_keeps_paths_that_contain_marker_words():
    assert artifact_file_paths([
        "src/git_commit_helper.py",
        "logs/git_error_report.txt",
    ]) == ["src/git_commit_helper.py", "logs/git_error_report.txt"]


def test_empty_and_none_input_return_empty_list():
    assert artifact_file_paths([]) == []
    assert artifact_file_paths(None) == []


def test_drops_whitespace_only_entries():
    assert artifact_file_paths(["  ", "\t\n", "src/real.py"]) == ["src/real.py"]
