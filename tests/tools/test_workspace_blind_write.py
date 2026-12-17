"""Whole-file writes of existing files require complete read coverage."""

import pytest

from snodo.tools.workspace import PathValidationError, WorkspaceMCP


def test_partial_range_read_refuses_whole_file_write(tmp_path):
    target = tmp_path / "module.py"
    original = "line1\nline2\nline3\nline4\nline5\n"
    target.write_text(original)
    workspace = WorkspaceMCP(str(tmp_path))

    assert workspace.read_file_lines("module.py", 2, 3) == "line2\nline3"

    with pytest.raises(PathValidationError) as excinfo:
        workspace.write_file("module.py", "replacement\n")

    message = str(excinfo.value)
    assert "module.py" in message
    assert "2 of 5 lines" in message
    assert "read it in full" in message.lower()
    assert "targeted edit" in message.lower()
    assert target.read_text() == original


def test_complete_read_allows_whole_file_overwrite(tmp_path):
    target = tmp_path / "module.py"
    target.write_text("one\ntwo\nthree\n")
    workspace = WorkspaceMCP(str(tmp_path))

    assert workspace.read_file("module.py") == "one\ntwo\nthree\n"
    assert workspace.write_file("module.py", "replaced\n") is True
    assert target.read_text() == "replaced\n"


def test_range_spanning_whole_file_counts_as_complete(tmp_path):
    target = tmp_path / "module.py"
    target.write_text("one\ntwo\nthree\n")
    workspace = WorkspaceMCP(str(tmp_path))

    workspace.read_file_lines("module.py", 1, 3)

    assert workspace.write_file("module.py", "replaced\n") is True
    assert target.read_text() == "replaced\n"


def test_creating_a_new_file_needs_no_read(tmp_path):
    workspace = WorkspaceMCP(str(tmp_path))

    assert workspace.write_file("brand_new.py", "x = 1\n") is True
    assert (tmp_path / "brand_new.py").read_text() == "x = 1\n"


def test_read_coverage_does_not_carry_between_sessions(tmp_path):
    target = tmp_path / "module.py"
    target.write_text("one\ntwo\n")
    first = WorkspaceMCP(str(tmp_path))
    assert first.read_file("module.py") == "one\ntwo\n"

    second = WorkspaceMCP(str(tmp_path))
    with pytest.raises(PathValidationError):
        second.write_file("module.py", "replacement\n")

    first.reset_read_coverage()
    with pytest.raises(PathValidationError):
        first.write_file("module.py", "replacement\n")


def test_coder_visible_refusal_clears_after_a_full_read(tmp_path):
    target = tmp_path / "module.py"
    target.write_text("one\ntwo\nthree\n")
    workspace = WorkspaceMCP(str(tmp_path))
    files = [{"path": "module.py", "content": "replacement\n", "action": "write"}]
    workspace.read_file_lines("module.py", 1, 1)

    refusals = workspace.blind_write_refusals(files)
    assert "module.py" in refusals
    assert "read it in full" in refusals["module.py"].lower()

    workspace.read_file("module.py")
    assert workspace.blind_write_refusals(files) == {}


def test_identical_rewrite_of_unread_file_is_allowed(tmp_path):
    target = tmp_path / "module.py"
    original = "one\ntwo\n"
    target.write_text(original)
    workspace = WorkspaceMCP(str(tmp_path))
    files = [{"path": "module.py", "content": original, "action": "write"}]

    assert workspace.blind_write_refusals(files) == {}
    assert workspace.write_file("module.py", original) is True
    assert target.read_text() == original


def test_differing_rewrite_of_same_unread_file_is_refused(tmp_path):
    target = tmp_path / "module.py"
    original = "one\ntwo\n"
    target.write_text(original)
    workspace = WorkspaceMCP(str(tmp_path))
    files = [{"path": "module.py", "content": "replacement\n", "action": "write"}]

    refusals = workspace.blind_write_refusals(files)
    assert "module.py" in refusals
    with pytest.raises(PathValidationError) as excinfo:
        workspace.write_file("module.py", "replacement\n")
    assert "module.py" in str(excinfo.value)
    assert target.read_text() == original
