"""Tests for Git MCP server.

FILE: tests/mcp/test_git.py

Tests cover:
- Git operations (create_branch, stage_files, commit, read_diff, get_status)
- Path validation and security
- Error handling
- 100% coverage
"""

import os
import subprocess
import tempfile
from pathlib import Path

import pytest
from snodo.tools.git import GitError, GitMCP, PathValidationError, get_git


@pytest.fixture
def temp_git_repo():
    """Create a temporary git repository for testing."""
    with tempfile.TemporaryDirectory() as tmpdir:
        # Initialize git repo
        subprocess.run(["git", "init"], cwd=tmpdir, check=True, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "test@example.com"],
            cwd=tmpdir,
            check=True,
            capture_output=True
        )
        subprocess.run(
            ["git", "config", "user.name", "Test User"],
            cwd=tmpdir,
            check=True,
            capture_output=True
        )

        # Create initial commit
        test_file = Path(tmpdir) / "README.md"
        test_file.write_text("# Test Repo")
        subprocess.run(["git", "add", "README.md"], cwd=tmpdir, check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", "Initial commit"],
            cwd=tmpdir,
            check=True,
            capture_output=True
        )

        git_mcp = GitMCP(tmpdir)
        yield git_mcp, tmpdir


# ========== INITIALIZATION TESTS ==========

def test_git_init_with_valid_root(temp_git_repo):
    """Test initializing GitMCP with valid root."""
    git_mcp, tmpdir = temp_git_repo
    assert git_mcp.project_root == Path(tmpdir).resolve()


def test_git_init_nonexistent_root_raises():
    """Test initializing with nonexistent root raises."""
    with pytest.raises(ValueError, match="does not exist"):
        GitMCP("/nonexistent/path/xyz123")


def test_git_init_file_as_root_raises():
    """Test initializing with file as root raises."""
    with tempfile.NamedTemporaryFile() as tmpfile:
        with pytest.raises(ValueError, match="not a directory"):
            GitMCP(tmpfile.name)


def test_git_init_not_git_repo_raises():
    """Test initializing with non-git directory raises."""
    with tempfile.TemporaryDirectory() as tmpdir:
        with pytest.raises(ValueError, match="Not a git repository"):
            GitMCP(tmpdir)


def test_git_init_subdirectory_of_repo():
    """GitMCP resolves the enclosing repo from a subdirectory (monorepo)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        subdir = root / "apps" / "myapp"
        subdir.mkdir(parents=True)

        subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "test@example.com"],
            cwd=root, check=True, capture_output=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "Test User"],
            cwd=root, check=True, capture_output=True,
        )
        (root / "README.md").write_text("# monorepo")
        subprocess.run(["git", "add", "README.md"], cwd=root, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

        git_mcp = GitMCP(str(subdir))

        assert git_mcp.project_root == subdir.resolve()
        assert str(git_mcp.repo.working_tree_dir) == str(root.resolve())

        status = git_mcp.get_status()
        assert "nothing to commit" in status or "working tree clean" in status


# ========== PATH VALIDATION TESTS ==========

def test_validate_path_relative(temp_git_repo):
    """Test validating relative path."""
    git_mcp, tmpdir = temp_git_repo
    path = git_mcp.validate_path("test.txt")

    assert path.is_relative_to(git_mcp.project_root)
    assert path.name == "test.txt"


def test_validate_path_nested_relative(temp_git_repo):
    """Test validating nested relative path."""
    git_mcp, tmpdir = temp_git_repo
    path = git_mcp.validate_path("subdir/file.txt")

    assert path.is_relative_to(git_mcp.project_root)
    assert "subdir" in path.parts


def test_validate_path_absolute_within_root(temp_git_repo):
    """Test validating absolute path within root."""
    git_mcp, tmpdir = temp_git_repo
    abs_path = git_mcp.project_root / "test.txt"
    validated = git_mcp.validate_path(str(abs_path))

    assert validated == abs_path


def test_validate_path_traversal_blocked(temp_git_repo):
    """Test that ../ path traversal is blocked."""
    git_mcp, _ = temp_git_repo
    with pytest.raises(PathValidationError, match="escapes project root"):
        git_mcp.validate_path("../outside.txt")


def test_validate_path_deep_traversal_blocked(temp_git_repo):
    """Test that ../../ deep traversal is blocked."""
    git_mcp, _ = temp_git_repo
    with pytest.raises(PathValidationError, match="escapes project root"):
        git_mcp.validate_path("../../etc/passwd")


def test_validate_path_absolute_outside_blocked(temp_git_repo):
    """Test that absolute path outside root is blocked."""
    git_mcp, _ = temp_git_repo
    with pytest.raises(PathValidationError, match="escapes project root"):
        git_mcp.validate_path("/etc/passwd")


# ========== CREATE BRANCH TESTS ==========

def test_create_branch(temp_git_repo):
    """Test creating a new branch."""
    git_mcp, tmpdir = temp_git_repo
    result = git_mcp.create_branch("feature-test")

    assert "feature-test" in result or result == ""

    # Verify branch was created
    branches = subprocess.run(
        ["git", "branch"],
        cwd=tmpdir,
        capture_output=True,
        text=True,
        check=True
    ).stdout
    assert "feature-test" in branches


def test_create_branch_already_exists_raises(temp_git_repo):
    """Test creating existing branch raises."""
    git_mcp, _ = temp_git_repo
    git_mcp.create_branch("existing")

    with pytest.raises(GitError):
        git_mcp.create_branch("existing")


@pytest.mark.parametrize("name", ["--upload-pack=x", "-d", "a..b"])
@pytest.mark.parametrize("operation", ["create_branch", "merge_branch", "delete_branch"])
def test_branch_operations_reject_invalid_names_before_git_mutation(temp_git_repo, name, operation):
    git_mcp, _ = temp_git_repo
    original_branch = git_mcp.repo.active_branch.name
    original_branches = {head.name for head in git_mcp.repo.heads}

    with pytest.raises(GitError, match="Invalid branch name"):
        getattr(git_mcp, operation)(name)

    assert git_mcp.repo.active_branch.name == original_branch
    assert {head.name for head in git_mcp.repo.heads} == original_branches


def test_create_nested_task_branch(temp_git_repo):
    git_mcp, _ = temp_git_repo
    name = "task/plan-1/task-2/implementation"

    git_mcp.create_branch(name)

    assert git_mcp.repo.active_branch.name == name


# ========== STAGE FILES TESTS ==========

def test_stage_files(temp_git_repo):
    """Test staging files."""
    git_mcp, tmpdir = temp_git_repo

    # Create a new file
    test_file = Path(tmpdir) / "new_file.txt"
    test_file.write_text("new content")

    git_mcp.stage_files(["new_file.txt"])

    # Verify file was staged
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=tmpdir,
        capture_output=True,
        text=True,
        check=True
    ).stdout
    assert "A  new_file.txt" in status or "new_file.txt" in status


def test_stage_files_multiple(temp_git_repo):
    """Test staging multiple files."""
    git_mcp, tmpdir = temp_git_repo

    # Create multiple files
    for i in range(3):
        test_file = Path(tmpdir) / f"file{i}.txt"
        test_file.write_text(f"content {i}")

    git_mcp.stage_files([f"file{i}.txt" for i in range(3)])

    # Verify all files staged
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=tmpdir,
        capture_output=True,
        text=True,
        check=True
    ).stdout
    for i in range(3):
        assert f"file{i}.txt" in status


def test_stage_files_empty_list(temp_git_repo):
    """Test staging empty list."""
    git_mcp, _ = temp_git_repo
    result = git_mcp.stage_files([])
    assert result == ""


def test_stage_files_path_validation(temp_git_repo):
    """Test staging files validates paths."""
    git_mcp, _ = temp_git_repo

    with pytest.raises(PathValidationError):
        git_mcp.stage_files(["../outside.txt"])


def test_stage_nonexistent_file_raises(temp_git_repo):
    """Test staging nonexistent file raises."""
    git_mcp, _ = temp_git_repo

    with pytest.raises(GitError):
        git_mcp.stage_files(["nonexistent.txt"])


# ========== COMMIT TESTS ==========

def test_commit(temp_git_repo):
    """Test creating a commit."""
    git_mcp, tmpdir = temp_git_repo

    # Create and stage a file
    test_file = Path(tmpdir) / "commit_test.txt"
    test_file.write_text("commit content")
    git_mcp.stage_files(["commit_test.txt"])

    result = git_mcp.commit("Test commit message")

    assert "commit_test.txt" in result or "Test commit message" in result


def test_get_head_sha(temp_git_repo):
    """Test reading the current HEAD sha."""
    git_mcp, tmpdir = temp_git_repo

    sha1 = git_mcp.get_head_sha()
    assert len(sha1) == 40
    assert all(c in "0123456789abcdef" for c in sha1)

    # A new commit changes the HEAD sha.
    test_file = Path(tmpdir) / "head_sha.txt"
    test_file.write_text("content")
    git_mcp.stage_files(["head_sha.txt"])
    git_mcp.commit("advance HEAD")
    sha2 = git_mcp.get_head_sha()
    assert sha2 != sha1


def test_commit_nothing_to_commit_raises(temp_git_repo):
    """Test committing with nothing staged raises."""
    git_mcp, _ = temp_git_repo

    with pytest.raises(GitError):
        git_mcp.commit("Empty commit")


def test_commit_with_multiline_message(temp_git_repo):
    """Test commit with multiline message."""
    git_mcp, tmpdir = temp_git_repo

    # Create and stage a file
    test_file = Path(tmpdir) / "multiline.txt"
    test_file.write_text("content")
    git_mcp.stage_files(["multiline.txt"])

    message = "Title\n\nBody line 1\nBody line 2"
    git_mcp.commit(message)

    # Verify commit created
    log = subprocess.run(
        ["git", "log", "-1", "--pretty=format:%B"],
        cwd=tmpdir,
        capture_output=True,
        text=True,
        check=True
    ).stdout
    assert "Title" in log


# ========== READ DIFF TESTS ==========

def test_read_diff_no_changes(temp_git_repo):
    """Test reading diff with no changes."""
    git_mcp, _ = temp_git_repo
    diff = git_mcp.read_diff()
    assert diff == ""


def test_read_diff_with_changes(temp_git_repo):
    """Test reading diff with changes."""
    git_mcp, tmpdir = temp_git_repo

    # Modify a file
    test_file = Path(tmpdir) / "README.md"
    test_file.write_text("# Modified content")

    diff = git_mcp.read_diff()

    assert "README.md" in diff
    assert "Modified content" in diff or "-# Test Repo" in diff


def test_read_diff_new_file(temp_git_repo):
    """Test diff shows new file."""
    git_mcp, tmpdir = temp_git_repo

    # Create new file
    test_file = Path(tmpdir) / "new.txt"
    test_file.write_text("new content")

    diff = git_mcp.read_diff()

    # Untracked files don't show in diff, only after staging
    git_mcp.stage_files(["new.txt"])
    diff = git_mcp.read_diff()
    assert "new.txt" in diff


# ========== GET STATUS TESTS ==========

def test_get_status_clean(temp_git_repo):
    """Test status on clean repo."""
    git_mcp, _ = temp_git_repo
    status = git_mcp.get_status()

    assert "nothing to commit" in status or "working tree clean" in status


def test_get_status_with_changes(temp_git_repo):
    """Test status with changes."""
    git_mcp, tmpdir = temp_git_repo

    # Modify file
    test_file = Path(tmpdir) / "README.md"
    test_file.write_text("modified")

    status = git_mcp.get_status()

    assert "README.md" in status
    assert "modified" in status.lower()


def test_get_status_untracked_files(temp_git_repo):
    """Test status shows untracked files."""
    git_mcp, tmpdir = temp_git_repo

    # Create new file
    test_file = Path(tmpdir) / "untracked.txt"
    test_file.write_text("untracked")

    status = git_mcp.get_status()

    assert "untracked.txt" in status
    assert "untracked" in status.lower()


# ========== MERGE BRANCH TESTS ==========

def test_merge_branch(temp_git_repo):
    """Test merging a branch into main."""
    git_mcp, tmpdir = temp_git_repo

    # Create a branch and add a commit
    git_mcp.create_branch("feature-merge")
    test_file = Path(tmpdir) / "merge_file.txt"
    test_file.write_text("merge content")
    git_mcp.stage_files(["merge_file.txt"])
    git_mcp.commit("Add merge file")

    # Merge back to main
    git_mcp.merge_branch("feature-merge")

    # Verify we're on main and the file exists
    branch_output = subprocess.run(
        ["git", "branch", "--show-current"],
        cwd=tmpdir, capture_output=True, text=True, check=True
    ).stdout.strip()
    assert branch_output == "main"
    assert test_file.exists()


def test_merge_branch_conflict(temp_git_repo):
    """Test merge conflict raises GitError."""
    git_mcp, tmpdir = temp_git_repo

    # Create divergent branches
    git_mcp.create_branch("conflict-branch")
    conflict_file = Path(tmpdir) / "README.md"
    conflict_file.write_text("branch content")
    git_mcp.stage_files(["README.md"])
    git_mcp.commit("Branch change")

    # Go back to main and make a conflicting change
    subprocess.run(["git", "checkout", "main"], cwd=tmpdir, check=True, capture_output=True)
    conflict_file.write_text("main content")
    git_mcp.stage_files(["README.md"])
    git_mcp.commit("Main change")

    with pytest.raises(GitError):
        git_mcp.merge_branch("conflict-branch")


def test_merge_branch_nonexistent(temp_git_repo):
    """Test merging a nonexistent branch raises GitError."""
    git_mcp, _ = temp_git_repo

    with pytest.raises(GitError):
        git_mcp.merge_branch("nonexistent-branch")


# ========== DELETE BRANCH TESTS ==========

def test_delete_branch(temp_git_repo):
    """Test deleting a branch."""
    git_mcp, tmpdir = temp_git_repo

    # Create and switch back from a branch
    git_mcp.create_branch("to-delete")
    subprocess.run(["git", "checkout", "main"], cwd=tmpdir, check=True, capture_output=True)

    git_mcp.delete_branch("to-delete")

    # Verify branch is gone
    branches = subprocess.run(
        ["git", "branch"],
        cwd=tmpdir, capture_output=True, text=True, check=True
    ).stdout
    assert "to-delete" not in branches


def test_delete_branch_current(temp_git_repo):
    """Test deleting current branch raises GitError."""
    git_mcp, _ = temp_git_repo

    git_mcp.create_branch("current-branch")
    # We're now on current-branch

    with pytest.raises(GitError):
        git_mcp.delete_branch("current-branch")


def test_delete_branch_nonexistent(temp_git_repo):
    """Test deleting nonexistent branch raises GitError."""
    git_mcp, _ = temp_git_repo

    with pytest.raises(GitError):
        git_mcp.delete_branch("nonexistent-branch")


# ========== CHECKOUT BRANCH TESTS ==========

def test_checkout_branch_nonexistent_raises(temp_git_repo):
    git_mcp, _ = temp_git_repo

    with pytest.raises(GitError, match="Git command failed"):
        git_mcp.checkout_branch("nonexistent-branch")


# ========== ERROR HANDLING TESTS ==========

@pytest.fixture
def empty_git_repo():
    """Create a git repo with no commits (triggers errors on diff/log)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        subprocess.run(["git", "init"], cwd=tmpdir, check=True, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "test@example.com"],
            cwd=tmpdir, check=True, capture_output=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "Test User"],
            cwd=tmpdir, check=True, capture_output=True,
        )
        git_mcp = GitMCP(tmpdir)
        yield git_mcp


def test_read_diff_empty_repo_raises(empty_git_repo):
    """read_diff raises on repo with no commits (no HEAD)."""
    with pytest.raises(GitError, match="Git command failed"):
        empty_git_repo.read_diff()


def test_log_empty_repo_raises(empty_git_repo):
    """log raises on repo with no commits."""
    with pytest.raises(GitError, match="Git command failed"):
        empty_git_repo.log()


def test_get_status_git_command_error(temp_git_repo):
    """get_status wraps GitCommandError as GitError."""
    from unittest.mock import MagicMock, patch

    import git as git_lib

    git_mcp, _ = temp_git_repo

    # Mock repo.git so that status() raises GitCommandError
    mock_git = MagicMock()
    mock_git.status.side_effect = git_lib.GitCommandError(
        "git status", 128, "fatal: something went wrong"
    )

    with patch.object(git_mcp, "repo") as mock_repo:
        mock_repo.git = mock_git
        with pytest.raises(GitError, match="Git command failed"):
            git_mcp.get_status()


def test_git_error_message_from_command(temp_git_repo):
    """Test that GitCommandError is wrapped with message."""
    git_mcp, _ = temp_git_repo

    with pytest.raises(GitError, match="Git command failed"):
        git_mcp.create_branch("main")  # branch 'main' already exists


# ========== GLOBAL INSTANCE TESTS ==========

def test_get_git_initializes(temp_git_repo):
    """Test get_git initializes instance."""
    _, tmpdir = temp_git_repo
    git = get_git(tmpdir)

    assert isinstance(git, GitMCP)
    assert git.project_root == Path(tmpdir).resolve()


def test_get_git_reuses_instance(temp_git_repo):
    """Test get_git returns same instance."""
    _, tmpdir = temp_git_repo
    git1 = get_git(tmpdir)
    git2 = get_git()

    assert git1 is git2


def test_get_git_no_init_raises():
    """Test get_git without init raises."""
    # Reset global instance
    import snodo.tools.git as git_module
    git_module._git_instance = None

    with pytest.raises(ValueError, match="not initialized"):
        get_git()


# ========== INTEGRATION TEST ==========

def test_complete_workflow(temp_git_repo):
    """Test complete git workflow."""
    git_mcp, tmpdir = temp_git_repo

    # Create branch
    git_mcp.create_branch("feature-workflow")

    # Create and stage file
    test_file = Path(tmpdir) / "workflow.txt"
    test_file.write_text("workflow content")
    git_mcp.stage_files(["workflow.txt"])

    # Check status
    status = git_mcp.get_status()
    assert "workflow.txt" in status

    # Commit
    git_mcp.commit("Add workflow file")

    # Verify clean status
    status = git_mcp.get_status()
    assert "nothing to commit" in status or "working tree clean" in status


# ========== READ-ONLY REF OPS TESTS (validator tool loop) ==========

def test_diff_between_refs_shows_change(temp_git_repo):
    """Test diff_between_refs returns the diff between two refs."""
    git_mcp, tmpdir = temp_git_repo

    # Make a change and commit
    test_file = Path(tmpdir) / "README.md"
    test_file.write_text("# Modified content")
    git_mcp.stage_files(["README.md"])
    git_mcp.commit("Modify README")

    diff = git_mcp.diff_between_refs("HEAD~1", "HEAD")

    assert "README.md" in diff
    assert "Modified content" in diff


def test_diff_between_refs_no_change(temp_git_repo):
    """Test diff_between_refs with identical refs returns empty."""
    git_mcp, _ = temp_git_repo

    diff = git_mcp.diff_between_refs("HEAD", "HEAD")
    assert diff == ""


def test_diff_between_refs_invalid_ref(temp_git_repo):
    """Test diff_between_refs with invalid ref raises GitError."""
    git_mcp, _ = temp_git_repo

    with pytest.raises(GitError):
        git_mcp.diff_between_refs("HEAD~999", "HEAD")


def test_show_reads_file_at_ref(temp_git_repo):
    """Test show reads a file's content at a specific ref."""
    git_mcp, tmpdir = temp_git_repo

    # Modify and commit
    test_file = Path(tmpdir) / "README.md"
    test_file.write_text("# Second version")
    git_mcp.stage_files(["README.md"])
    git_mcp.commit("Update README")

    content = git_mcp.show("HEAD", "README.md")
    assert "# Second version" in content


def test_show_missing_path_returns_not_found_at_ref(temp_git_repo):
    """A path absent from a valid ref is an ordinary inspection result."""
    git_mcp, _ = temp_git_repo

    assert git_mcp.show("HEAD", "src/not-a-real-file.py") == "not found at HEAD"


def test_show_unknown_ref_still_raises_git_error(temp_git_repo):
    """An invalid ref remains an operational error, not a missing path."""
    git_mcp, _ = temp_git_repo

    with pytest.raises(GitError):
        git_mcp.show("no-such-ref", "README.md")


def test_show_reads_file_at_previous_ref(temp_git_repo):
    """Test show reads the old version at HEAD~1."""
    git_mcp, tmpdir = temp_git_repo

    # Modify and commit
    test_file = Path(tmpdir) / "README.md"
    test_file.write_text("# Second version")
    git_mcp.stage_files(["README.md"])
    git_mcp.commit("Update README")

    content = git_mcp.show("HEAD~1", "README.md")
    assert "# Test Repo" in content


@pytest.mark.parametrize("path", [".", "./", ""])
def test_show_lists_repository_root_at_ref(temp_git_repo, path):
    """Root spellings return the selected ref's top-level tree listing."""
    git_mcp, _ = temp_git_repo

    listing = git_mcp.show("HEAD", path)

    assert "README.md" in listing.splitlines()


def test_show_lists_subdirectory_at_ref(temp_git_repo):
    git_mcp, root = temp_git_repo
    source = Path(root) / "src"
    source.mkdir()
    (source / "main.py").write_text("print('hello')")
    git_mcp.stage_files(["src/main.py"])
    git_mcp.commit("Add source file")

    listing = git_mcp.show("HEAD", "src")

    assert "main.py" in listing


def test_show_root_refuses_path_outside_repository(temp_git_repo):
    git_mcp, _ = temp_git_repo

    with pytest.raises(PathValidationError):
        git_mcp.show("HEAD", "../outside")


def test_show_path_validation(temp_git_repo):
    """Test show validates path is within project root."""
    git_mcp, _ = temp_git_repo

    with pytest.raises(PathValidationError):
        git_mcp.show("HEAD", "../../../etc/passwd")


def test_show_nonexistent_file_at_ref(temp_git_repo):
    """A path absent at the ref is returned as an inspection result."""
    git_mcp, _ = temp_git_repo

    assert git_mcp.show("HEAD", "nonexistent.txt") == "not found at HEAD"


def test_log_returns_recent_commits(temp_git_repo):
    """Test log returns recent commits in oneline format."""
    git_mcp, tmpdir = temp_git_repo

    # Make two more commits
    for i in range(2):
        test_file = Path(tmpdir) / f"file{i}.txt"
        test_file.write_text(f"content {i}")
        git_mcp.stage_files([f"file{i}.txt"])
        git_mcp.commit(f"Add file {i}")

    log = git_mcp.log(3)

    lines = log.strip().split("\n")
    assert len(lines) == 3
    # Each line should have a hash and message
    for line in lines:
        assert len(line) > 10  # hash + message


def test_log_default_count(temp_git_repo):
    """Test log defaults to 5 commits."""
    git_mcp, tmpdir = temp_git_repo

    # Make 3 more commits (4 total including initial)
    for i in range(3):
        test_file = Path(tmpdir) / f"extra{i}.txt"
        test_file.write_text(f"extra {i}")
        git_mcp.stage_files([f"extra{i}.txt"])
        git_mcp.commit(f"Extra {i}")

    log = git_mcp.log()
    lines = log.strip().split("\n")
    assert len(lines) == 4  # only 4 commits exist


def test_diff_between_refs_post_execute_scenario(temp_git_repo):
    """Simulate post-execute: diff HEAD~1..HEAD shows the committed change."""
    git_mcp, tmpdir = temp_git_repo

    # Simulate executor: write file, stage, commit
    src_file = Path(tmpdir) / "src" / "module.py"
    src_file.parent.mkdir(parents=True, exist_ok=True)
    src_file.write_text("def new_function():\n    return 42\n")
    git_mcp.stage_files(["src/module.py"])
    git_mcp.commit("feat: add new function")

    # Post-execute validator reads what changed
    diff = git_mcp.diff_between_refs("HEAD~1", "HEAD")

    assert "src/module.py" in diff
    assert "new_function" in diff
    assert "return 42" in diff


def test_merge_branch_succeeds_with_unrelated_dirty_file(temp_git_repo):
    """merge_branch succeeds when already on main and an unrelated file is dirty."""
    git_mcp, tmpdir = temp_git_repo

    # Create feature branch changing feature.py
    git_mcp.create_branch("feature-b")
    feat_file = Path(tmpdir) / "feature.py"
    feat_file.write_text("print('feature')\n")
    git_mcp.stage_files(["feature.py"])
    git_mcp.commit("add feature")

    # Switch back to main
    subprocess.run(["git", "checkout", "main"], cwd=tmpdir, check=True, capture_output=True)

    # Create an unrelated dirty file on main
    unrelated = Path(tmpdir) / "unrelated.txt"
    unrelated.write_text("dirty content\n")

    # Call merge_branch("feature-b") — should succeed cleanly
    result = git_mcp.merge_branch("feature-b", base="main")
    assert "add feature" in result or "Fast-forward" in result or "Merge" in result or result == ""

    # Verify feature.py exists and unrelated.txt remains dirty
    assert feat_file.exists()
    assert unrelated.read_text() == "dirty content\n"


def test_merge_branch_reports_colliding_participating_files(temp_git_repo):
    """merge_branch cites participating files when a local change collides with a branch file."""
    git_mcp, tmpdir = temp_git_repo

    # Create feature branch modifying README.md
    git_mcp.create_branch("feature-c")
    readme = Path(tmpdir) / "README.md"
    readme.write_text("# Updated Repo in feature-c\n")
    git_mcp.stage_files(["README.md"])
    git_mcp.commit("update README in feature-c")

    # Switch back to main
    subprocess.run(["git", "checkout", "main"], cwd=tmpdir, check=True, capture_output=True)

    # Modify README.md locally on main (dirty colliding file)
    readme.write_text("# Dirty local README\n")

    # Call merge_branch("feature-c") — should raise GitError citing README.md
    with pytest.raises(GitError) as exc_info:
        git_mcp.merge_branch("feature-c", base="main")

    assert "Local changes collide with participating branch file(s) [README.md]" in str(exc_info.value)


def test_merge_branch_fails_with_staged_unrelated_file(temp_git_repo):
    """merge_branch fails when a staged file in index overlaps 3-way merge paths."""
    git_mcp, tmpdir = temp_git_repo

    # 1. Create feature branch off initial commit (merge-base)
    git_mcp.create_branch("feature-d")
    feat_file = Path(tmpdir) / "feature.py"
    feat_file.write_text("print('feature')\n")
    git_mcp.stage_files(["feature.py"])
    git_mcp.commit("add feature")

    # 2. Switch to main and add/commit scripts/deploy.sh
    subprocess.run(["git", "checkout", "main"], cwd=tmpdir, check=True, capture_output=True)
    script = Path(tmpdir) / "scripts" / "deploy.sh"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("#!/bin/bash\necho v1\n")
    git_mcp.stage_files(["scripts/deploy.sh"])
    git_mcp.commit("add deploy.sh on main")

    # 3. Modify and STAGE scripts/deploy.sh on main (staged in index)
    script.write_text("#!/bin/bash\necho v2 staged\n")
    git_mcp.stage_files(["scripts/deploy.sh"])

    # 4. Call merge_branch("feature-d") — strategy ort 3-way merge fails on staged file
    with pytest.raises(GitError) as exc_info:
        git_mcp.merge_branch("feature-d", base="main")

    assert "Staged changes in index would be overwritten by merge" in str(exc_info.value)
    assert "scripts/deploy.sh" in str(exc_info.value)


def test_diff_between_refs_accepts_ref_range_and_two_refs(temp_git_repo):
    git_mcp, tmpdir = temp_git_repo
    path = Path(tmpdir) / "README.md"
    path.write_text("# Changed\n")
    subprocess.run(["git", "add", "README.md"], cwd=tmpdir, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "change"], cwd=tmpdir, check=True, capture_output=True)
    head = git_mcp.get_head_sha()
    parent = f"{head}^"

    assert "# Changed" in git_mcp.diff_between_refs(parent)
    assert "# Changed" in git_mcp.diff_between_refs(f"{parent}..{head}", "HEAD")
    assert "# Changed" in git_mcp.diff_between_refs(parent, head)
    # Issue #1047: do not append HEAD to a range that already ends in HEAD.
    assert "# Changed" in git_mcp.diff_between_refs(f"{parent}..HEAD", "HEAD")

    with pytest.raises(GitError, match="Could not read diff"):
        git_mcp.diff_between_refs("not-a-real-ref", "HEAD")


# ========== BASE BRANCH PINNING TESTS ==========

def _git_out(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def _set_remote_head(cwd, branch):
    subprocess.run(
        ["git", "symbolic-ref", "refs/remotes/origin/HEAD", f"refs/remotes/origin/{branch}"],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def test_resolve_base_branch_pin_wins_over_remote_default(temp_git_repo, monkeypatch):
    from snodo.tools.git import resolve_base_branch

    _, tmpdir = temp_git_repo
    subprocess.run(["git", "branch", "release/v1"], cwd=tmpdir, check=True, capture_output=True)
    _set_remote_head(tmpdir, "release/v1")
    monkeypatch.setenv("SNODO_BASE_BRANCH", "pinned-base")

    assert resolve_base_branch(tmpdir) == "pinned-base"


def test_resolve_base_branch_without_pin_is_unchanged(temp_git_repo, monkeypatch):
    from snodo.tools.git import resolve_base_branch

    _, tmpdir = temp_git_repo
    monkeypatch.delenv("SNODO_BASE_BRANCH", raising=False)

    assert resolve_base_branch(tmpdir) == "main"


def test_resolve_base_branch_keeps_slashes_in_remote_default(temp_git_repo, monkeypatch):
    from snodo.tools.git import resolve_base_branch

    _, tmpdir = temp_git_repo
    subprocess.run(["git", "branch", "release/v1"], cwd=tmpdir, check=True, capture_output=True)
    _set_remote_head(tmpdir, "release/v1")
    monkeypatch.delenv("SNODO_BASE_BRANCH", raising=False)

    assert resolve_base_branch(tmpdir) == "release/v1"


def test_resolve_base_branch_empty_pin_is_ignored(temp_git_repo, monkeypatch):
    from snodo.tools.git import resolve_base_branch

    _, tmpdir = temp_git_repo
    subprocess.run(["git", "branch", "release/v1"], cwd=tmpdir, check=True, capture_output=True)
    _set_remote_head(tmpdir, "release/v1")
    monkeypatch.setenv("SNODO_BASE_BRANCH", "")

    assert resolve_base_branch(tmpdir) == "release/v1"


def test_resolve_base_to_pin_current_on_branch(temp_git_repo):
    from snodo.tools.git import resolve_base_branch_to_pin

    _, tmpdir = temp_git_repo
    subprocess.run(
        ["git", "checkout", "-b", "release/current"], cwd=tmpdir, check=True, capture_output=True
    )

    assert resolve_base_branch_to_pin(tmpdir, "current") == "release/current"


def test_resolve_base_to_pin_current_detached_gives_sha(temp_git_repo):
    from snodo.tools.git import resolve_base_branch_to_pin

    _, tmpdir = temp_git_repo
    head = _git_out(tmpdir, "rev-parse", "HEAD")
    subprocess.run(
        ["git", "checkout", "--detach", "HEAD"], cwd=tmpdir, check=True, capture_output=True
    )

    assert resolve_base_branch_to_pin(tmpdir, "current") == head


def test_resolve_base_to_pin_full_and_short_sha(temp_git_repo):
    from snodo.tools.git import resolve_base_branch_to_pin

    _, tmpdir = temp_git_repo
    head = _git_out(tmpdir, "rev-parse", "HEAD")

    assert resolve_base_branch_to_pin(tmpdir, head) == head
    assert resolve_base_branch_to_pin(tmpdir, head[:7]) == head


def test_resolve_base_to_pin_branch_named_like_hex_wins(temp_git_repo):
    from snodo.tools.git import resolve_base_branch_to_pin

    _, tmpdir = temp_git_repo
    subprocess.run(["git", "branch", "abcdef0"], cwd=tmpdir, check=True, capture_output=True)

    assert resolve_base_branch_to_pin(tmpdir, "abcdef0") == "abcdef0"


def test_resolve_base_to_pin_remote_branch(temp_git_repo):
    from snodo.tools.git import resolve_base_branch_to_pin

    _, tmpdir = temp_git_repo
    subprocess.run(
        ["git", "update-ref", "refs/remotes/origin/release/remote", "HEAD"],
        cwd=tmpdir,
        check=True,
        capture_output=True,
    )

    assert resolve_base_branch_to_pin(tmpdir, "release/remote") == "release/remote"


def test_resolve_base_to_pin_nothing_uses_today_resolution(temp_git_repo, monkeypatch):
    from snodo.tools.git import resolve_base_branch_to_pin

    _, tmpdir = temp_git_repo
    monkeypatch.delenv("SNODO_BASE_BRANCH", raising=False)

    assert resolve_base_branch_to_pin(tmpdir, None) == "main"


def test_resolve_base_to_pin_unknown_value_names_value_and_forms(temp_git_repo):
    from snodo.tools.git import resolve_base_branch_to_pin

    _, tmpdir = temp_git_repo

    with pytest.raises(GitError) as exc_info:
        resolve_base_branch_to_pin(tmpdir, "not-a-base")

    message = str(exc_info.value)
    assert "not-a-base" in message
    assert "current" in message
    assert "branch" in message
    assert "sha" in message


def test_resolve_base_to_pin_rejects_option_like_value(temp_git_repo):
    from snodo.tools.git import resolve_base_branch_to_pin

    _, tmpdir = temp_git_repo

    with pytest.raises(GitError, match="--upload-pack"):
        resolve_base_branch_to_pin(tmpdir, "--upload-pack=evil")


def test_resolve_base_to_pin_rejects_non_commit_sha(temp_git_repo):
    from snodo.tools.git import resolve_base_branch_to_pin

    _, tmpdir = temp_git_repo
    tree = _git_out(tmpdir, "rev-parse", "HEAD^{tree}")

    with pytest.raises(GitError, match=tree):
        resolve_base_branch_to_pin(tmpdir, tree)


def test_pin_base_branch_sets_environment(monkeypatch):
    from snodo.tools.git import pin_base_branch

    # A tracked write lets monkeypatch restore the pre-test value even though
    # the helper writes to os.environ directly.
    monkeypatch.setenv("SNODO_BASE_BRANCH", "before")
    pin_base_branch("release/v2")

    assert os.environ["SNODO_BASE_BRANCH"] == "release/v2"


def test_is_commit_sha_recognizes_full_sha():
    from snodo.tools.git import is_commit_sha

    assert is_commit_sha("a" * 40)
    assert not is_commit_sha("a" * 7)
    assert not is_commit_sha("main")
