"""Tests for git worktree lifecycle and task-branch merge.

FILE: tests/infrastructure/test_worktree.py
"""

import subprocess
import tempfile
from pathlib import Path

import pytest
from snodo.infrastructure.worktree import (
    WorktreeIsolationError,
    check_spec_paths_exist,
    create_worktree,
    delete_task_branch,
    merge_task_branch,
    remove_worktree,
    surface_untracked_files,
    task_branch_name,
    teardown_task_worktree,
    worktree_path,
    workspace_roots,
    planned_spec_paths,
)
from snodo.infrastructure.worktree import _spec_overlap_paths, _spec_referenced_paths
from snodo.tools.git import GitError, resolve_base_branch


def _init_repo(root: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=root, check=True)
    (root / "README.md").write_text("init\n")
    subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=root, check=True)


def _current_branch(root: Path) -> str:
    return subprocess.run(
        ["git", "branch", "--show-current"], cwd=root,
        capture_output=True, text=True, check=True,
    ).stdout.strip()


def _branches(root: Path) -> str:
    return subprocess.run(
        ["git", "branch"], cwd=root, capture_output=True, text=True, check=True,
    ).stdout


@pytest.fixture
def repo():
    with tempfile.TemporaryDirectory() as d:
        # Keep the sibling worktree container isolated per fixture. This also
        # lets the retry tests prove preservation without cross-test paths.
        root = Path(d) / "project"
        root.mkdir()
        _init_repo(root)
        yield root


# === resolve_base_branch ===

def test_resolve_base_branch_defaults_to_main(repo):
    assert resolve_base_branch(str(repo)) == "main"


def test_resolve_base_branch_uses_remote_head(repo):
    # Simulate a repository whose remote default is not main.
    subprocess.run(["git", "init", "-qb", "master"], cwd=repo, check=True)
    subprocess.run(
        ["git", "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/master"],
        cwd=repo, check=True,
    )
    assert resolve_base_branch(str(repo)) == "master"


def test_list_task_branches_uses_batched_merge_query_not_per_branch_ancestry(repo, monkeypatch):
    """Listing many branches must not launch a git ancestry check per branch."""
    from git import Repo
    from snodo.infrastructure.worktree import list_task_branches

    for index in range(8):
        subprocess.run(["git", "branch", f"task/task-{index}"], cwd=repo, check=True)

    ancestry_calls = []

    def unexpected_ancestry(self, *args, **kwargs):
        ancestry_calls.append(args)
        return False

    monkeypatch.setattr(Repo, "is_ancestor", unexpected_ancestry)
    available, branches = list_task_branches(str(repo))

    assert available
    assert len(branches) == 8
    assert ancestry_calls == []


# === unborn HEAD (no commits) — fail loud, never degrade to no isolation ===

def _init_unborn_repo(root: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=root, check=True)


def test_create_worktree_on_unborn_head_raises(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    _init_unborn_repo(root)

    with pytest.raises(WorktreeIsolationError, match="no commits"):
        create_worktree(str(root), "task_1", "do the thing")


def test_setup_for_task_on_unborn_head_propagates(tmp_path):
    """setup_for_task must not swallow the isolation failure and return None.

    Returning None is the silent-degradation path: the caller would run the
    agent in the operator's working tree. The structural error must surface
    so a human can decide (Fixes #29).
    """
    from snodo.infrastructure.worktree import setup_for_task

    root = tmp_path / "proj"
    root.mkdir()
    _init_unborn_repo(root)

    with pytest.raises(WorktreeIsolationError, match="no commits"):
        setup_for_task(str(root), "task_1", "do the thing")


# === create_worktree branches off the resolved base ===

def test_create_worktree_branches_off_non_main_base(repo):
    # Make the default branch "master" (rename main -> master).
    subprocess.run(["git", "branch", "-m", "main", "master"], cwd=repo, check=True)
    subprocess.run(
        ["git", "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/master"],
        cwd=repo, check=True,
    )
    # Add a commit on master so we can tell the worktree branched from it.
    (repo / "base_only.txt").write_text("base\n")
    subprocess.run(["git", "add", "base_only.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "base commit"], cwd=repo, check=True)

    wt = create_worktree(str(repo), "task_1", "do the thing")

    assert wt.exists()
    assert (wt / "base_only.txt").exists()  # inherited from master, not main


def test_create_worktree_prepares_dependencies_before_return(repo, monkeypatch):
    calls = []

    def prepare(path, protocol=None):
        calls.append((Path(path), protocol))
        return type("Result", (), {"status": "executed", "command": "npm ci"})()

    monkeypatch.setattr("snodo.infrastructure.environment.prepare_environment", prepare)
    protocol = object()
    wt = create_worktree(str(repo), "task_prepare", "install dependencies", protocol=protocol)

    assert calls == [(wt, protocol)]
    assert wt.exists()


def test_create_worktree_propagates_failed_dependency_setup(repo, monkeypatch):
    from snodo.infrastructure.environment import EnvironmentPrepError

    def fail(path, protocol=None):
        raise EnvironmentPrepError("npm ci", 127, "npm: command not found")

    monkeypatch.setattr("snodo.infrastructure.environment.prepare_environment", fail)

    with pytest.raises(EnvironmentPrepError, match="npm: command not found"):
        create_worktree(str(repo), "task_prepare_fail", "install dependencies")


def test_plan_scopes_branch_and_worktree_names(repo):
    first = create_worktree(str(repo), "task_1_1", "Add the shared feature", plan_name="alpha")
    second = create_worktree(str(repo), "task_1_1", "Add the shared feature", plan_name="beta")

    assert first != second
    assert first == worktree_path(str(repo), "task_1_1", "alpha")
    assert second == worktree_path(str(repo), "task_1_1", "beta")
    branches = _branches(repo)
    assert "task/alpha/task_1_1/add-the-shared-feature" in branches
    assert "task/beta/task_1_1/add-the-shared-feature" in branches


def test_plan_run_reuses_existing_legacy_worktree(repo):
    legacy_path = create_worktree(str(repo), "task_1_1", "Add the shared feature")
    legacy_branch = task_branch_name("task_1_1", "Add the shared feature")

    reused = create_worktree(
        str(repo), "task_1_1", "Add the shared feature", plan_name="alpha"
    )

    assert reused == legacy_path
    assert legacy_path.exists()
    assert legacy_branch in _branches(repo)
    assert reused != worktree_path(str(repo), "task_1_1", "alpha")


def test_plan_run_ignores_unrelated_legacy_worktree(repo):
    legacy_path = worktree_path(str(repo), "task_1_1")
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "branch", "foreign"], cwd=repo, check=True)
    subprocess.run(["git", "worktree", "add", str(legacy_path), "foreign"], cwd=repo, check=True)

    scoped = create_worktree(str(repo), "task_1_1", "Add the shared feature", plan_name="alpha")

    assert scoped == worktree_path(str(repo), "task_1_1", "alpha")
    assert scoped.exists()
    assert legacy_path.exists()
    assert _current_branch(legacy_path) == "foreign"


def test_plan_run_ignores_legacy_branch_without_its_worktree(repo):
    legacy_branch = task_branch_name("task_1_1", "Add the shared feature")
    subprocess.run(["git", "branch", legacy_branch], cwd=repo, check=True)

    scoped = create_worktree(str(repo), "task_1_1", "Add the shared feature", plan_name="alpha")

    assert scoped == worktree_path(str(repo), "task_1_1", "alpha")
    assert legacy_branch in _branches(repo)


def test_retry_reuses_existing_worktree_without_discarding_work(repo):
    """A retry keeps artifacts in an existing task worktree (ticket 4TICKET)."""
    wt = create_worktree(str(repo), "task_retry", "Implement the feature")
    (wt / "finished.py").write_text("finished = True\n")
    branch = task_branch_name("task_retry", "Implement the feature")

    reused = create_worktree(str(repo), "task_retry", "Implement the feature")

    assert reused == wt
    assert (wt / "finished.py").read_text() == "finished = True\n"
    assert branch in _branches(repo)


def test_retry_reuses_existing_branch_without_deleting_commits(repo):
    """A branch left without its checkout is reattached with its commits intact."""
    wt = create_worktree(str(repo), "task_retry", "Implement the feature")
    (wt / "finished.py").write_text("finished = True\n")
    subprocess.run(["git", "add", "finished.py"], cwd=wt, check=True)
    subprocess.run(["git", "commit", "-qm", "finished work"], cwd=wt, check=True)
    branch = task_branch_name("task_retry", "Implement the feature")
    head = subprocess.check_output(["git", "rev-parse", branch], cwd=repo, text=True).strip()
    subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=repo, check=True)

    reused = create_worktree(str(repo), "task_retry", "Implement the feature")

    assert reused == wt
    assert (wt / "finished.py").read_text() == "finished = True\n"
    assert subprocess.check_output(
        ["git", "rev-parse", branch], cwd=repo, text=True,
    ).strip() == head


# === merge_task_branch ===

def test_merge_task_branch_success(repo):
    branch = task_branch_name("task_1", "add feature")
    subprocess.run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
    (repo / "feature.txt").write_text("feature\n")
    subprocess.run(["git", "add", "feature.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "feature"], cwd=repo, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)

    assert merge_task_branch(str(repo), branch) == ("merged", [])

    assert _current_branch(repo) == "main"
    assert (repo / "feature.txt").exists()  # base branch now has the commit


def test_merge_task_branch_targets_integration_ref(repo):
    subprocess.run(["git", "checkout", "-qb", "integration"], cwd=repo, check=True)
    branch = task_branch_name("task_target", "add feature")
    subprocess.run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
    (repo / "feature.txt").write_text("feature\n")
    subprocess.run(["git", "add", "feature.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "feature"], cwd=repo, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)

    assert merge_task_branch(str(repo), branch, target_ref="integration") == ("merged", [])
    assert "feature.txt" not in subprocess.run(
        ["git", "ls-tree", "--name-only", "main"], cwd=repo, capture_output=True,
        text=True, check=True,
    ).stdout.splitlines()
    assert (repo / "feature.txt").exists()


def test_merge_task_branch_targets_linked_integration_worktree(repo, tmp_path):
    integration = tmp_path / "integration"
    subprocess.run(["git", "branch", "integration"], cwd=repo, check=True)
    subprocess.run(["git", "worktree", "add", str(integration), "integration"], cwd=repo, check=True)
    branch = task_branch_name("task_linked", "add feature")
    subprocess.run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
    (repo / "feature.txt").write_text("feature\n")
    subprocess.run(["git", "add", "feature.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "feature"], cwd=repo, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
    root_head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    root_status = subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=no"], cwd=repo, text=True
    )

    assert merge_task_branch(str(repo), branch, target_ref="integration") == ("merged", [])

    assert _current_branch(repo) == "main"
    assert subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip() == root_head
    assert subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=no"], cwd=repo, text=True
    ) == root_status
    assert (integration / "feature.txt").read_text() == "feature\n"


def test_conflicting_merge_into_linked_worktree_aborts_cleanly(repo, tmp_path):
    integration = tmp_path / "integration"
    subprocess.run(["git", "branch", "integration"], cwd=repo, check=True)
    subprocess.run(["git", "worktree", "add", str(integration), "integration"], cwd=repo, check=True)
    branch = task_branch_name("task_conflict", "conflicting change")
    subprocess.run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
    (repo / "README.md").write_text("task version\n")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "task change"], cwd=repo, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
    (integration / "README.md").write_text("integration version\n")
    subprocess.run(["git", "add", "README.md"], cwd=integration, check=True)
    subprocess.run(["git", "commit", "-qm", "integration change"], cwd=integration, check=True)

    assert merge_task_branch(str(repo), branch, target_ref="integration") == ("conflict", ["README.md"])

    assert branch in _branches(repo)
    assert (integration / "README.md").read_text() == "integration version\n"
    assert subprocess.check_output(["git", "status", "--porcelain"], cwd=integration, text=True) == ""
    assert subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=no"], cwd=repo, text=True
    ) == ""


def test_merge_task_branch_conflict(repo):
    branch = task_branch_name("task_1", "conflicting change")
    subprocess.run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
    (repo / "README.md").write_text("branch content\n")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "branch change"], cwd=repo, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
    (repo / "README.md").write_text("main content\n")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "main change"], cwd=repo, check=True)

    status, paths = merge_task_branch(str(repo), branch)
    assert status == "conflict"
    assert paths == ["README.md"]

    # Base branch is left clean (merge aborted) and the source branch survives.
    assert _current_branch(repo) == "main"
    assert "README.md" not in _current_branch(repo)  # sanity: no conflict markers path
    assert branch in _branches(repo)


def test_merge_task_branch_nonexistent_raises(repo):
    with pytest.raises(GitError):
        merge_task_branch(str(repo), "task/nope/missing")


def test_concurrent_merges_serialize_and_both_succeed(repo):
    """Concurrent tasks merging at the same moment serialize on merge_lock and both land."""
    import concurrent.futures

    branch1 = task_branch_name("task_1", "feature one")
    subprocess.run(["git", "checkout", "-qb", branch1], cwd=repo, check=True)
    (repo / "feature1.txt").write_text("feature 1\n")
    subprocess.run(["git", "add", "feature1.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "feature 1"], cwd=repo, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)

    branch2 = task_branch_name("task_2", "feature two")
    subprocess.run(["git", "checkout", "-qb", branch2], cwd=repo, check=True)
    (repo / "feature2.txt").write_text("feature 2\n")
    subprocess.run(["git", "add", "feature2.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "feature 2"], cwd=repo, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        f1 = executor.submit(merge_task_branch, str(repo), branch1)
        f2 = executor.submit(merge_task_branch, str(repo), branch2)
        res1 = f1.result()
        res2 = f2.result()

    assert res1 == ("merged", [])
    assert res2 == ("merged", [])
    assert (repo / "feature1.txt").exists()
    assert (repo / "feature2.txt").exists()
    assert not (repo / ".git" / "index.lock").exists()
    assert not (repo / ".git" / "HEAD.lock").exists()



# === delete_task_branch ===

def test_delete_task_branch(repo):
    branch = task_branch_name("task_1", "delete me")
    subprocess.run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)

    delete_task_branch(str(repo), branch)
    assert branch not in _branches(repo)


# === teardown_task_worktree: worktree first, then only merged branches ===

def test_teardown_removes_worktree_and_merged_branch(repo):
    branch = task_branch_name("task_1", "add feature")
    create_worktree(str(repo), "task_1", "add feature")
    _commit_in_worktree(repo, "feature.txt")
    merge_task_branch(str(repo), branch)

    teardown_task_worktree(str(repo), "task_1")

    assert not worktree_path(str(repo), "task_1").exists()
    assert branch not in _branches(repo)


def test_teardown_keeps_unmerged_branch(repo):
    """A branch whose work is not in the base is the only copy — it survives."""
    branch = task_branch_name("task_1", "add feature")
    create_worktree(str(repo), "task_1", "add feature")
    _commit_in_worktree(repo, "feature.txt")

    teardown_task_worktree(str(repo), "task_1")

    assert not worktree_path(str(repo), "task_1").exists()
    assert branch in _branches(repo)


def test_remove_worktree_reconciles_metadata_after_git_failure(repo, monkeypatch):
    """A failed Git removal must not leave a ghost worktree registration."""
    from contextlib import nullcontext
    from git import GitCommandError
    from types import SimpleNamespace
    from snodo.tools.git import open_repo

    wt = create_worktree(str(repo), "task_ghost", "remove me")
    git_repo = open_repo(str(repo))

    class GitProxy:
        def worktree(self, command, *args):
            if command == "list":
                return git_repo.git.worktree(command, *args)
            raise GitCommandError(
                "git worktree remove", 1, stderr="simulated failure"
            )

    failing_repo = SimpleNamespace(common_dir=git_repo.common_dir, git=GitProxy())
    monkeypatch.setattr(
        "snodo.tools.git.open_repo", lambda project_root: nullcontext(failing_repo)
    )

    remove_worktree(str(repo), "task_ghost")

    assert not wt.exists()
    assert str(wt.resolve()) not in subprocess.run(
        ["git", "worktree", "list", "--porcelain"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def test_remove_plan_task_worktree_created_from_real_spec(repo, caplog):
    """A planned task may use its legacy path, selected via its real spec."""
    spec = "Implement the normal feature"
    wt = create_worktree(str(repo), "task_plan_cleanup", spec)
    # Plan creation selects the existing legacy path using the real-spec branch.
    assert create_worktree(
        str(repo), "task_plan_cleanup", spec, plan_name="release"
    ) == wt

    remove_worktree(str(repo), "task_plan_cleanup", "release")

    assert not wt.exists()
    assert "is not owned by project" not in caplog.text


def test_remove_worktree_refuses_worktree_registered_to_another_project(tmp_path, caplog):
    project = tmp_path / "project"
    foreign_project = tmp_path / "foreign"
    project.mkdir()
    foreign_project.mkdir()
    _init_repo(project)
    _init_repo(foreign_project)
    wt = create_worktree(str(foreign_project), "task_foreign", "foreign task")

    remove_worktree(str(project), "task_foreign")

    assert wt.exists()
    assert "is not owned by project" in caplog.text


def _commit_in_worktree(repo, filename):
    wt = worktree_path(str(repo), "task_1")
    (wt / filename).write_text("work\n")
    subprocess.run(["git", "add", filename], cwd=wt, check=True)
    subprocess.run(["git", "commit", "-qm", "work"], cwd=wt, check=True)


# === spec-referenced paths must exist in the worktree (issue #93) ===

def test_check_spec_paths_exist_flags_missing_cited_file(repo):
    """A spec citing a path absent from the worktree is flagged before dispatch."""
    missing = check_spec_paths_exist(
        str(repo),
        "Implement the card footer per docs/design/card-footer-qr.html",
    )
    assert "docs/design/card-footer-qr.html" in missing


def test_check_spec_paths_exist_flags_paths_meant_to_be_created(repo):
    """A spec naming a path the task is meant to create IS flagged — that is
    the false positive the warning tolerates. The check warns rather than
    halts precisely because only the operator can tell 'to be created' from
    'cited as authority'."""
    missing = check_spec_paths_exist(
        str(repo),
        "Create src/parser.py and tests/test_parser.py",
    )
    assert "src/parser.py" in missing
    # tests/ is governance/authority-adjacent and ignored.
    assert "tests/test_parser.py" not in missing


def test_check_spec_paths_exist_ignores_governance_paths(repo):
    """Specs citing docs/decisions or .snodo are not flagged — the coder must
    not read those as authority anyway."""
    missing = check_spec_paths_exist(
        str(repo),
        "Follow docs/decisions/0001 and the .snodo protocol",
    )
    assert missing == []


def test_check_spec_paths_exist_flags_real_path_but_not_slash_prose(repo):
    """A real cited path is flagged; slash-containing prose is not (Fixes #99).

    The detector must not match anything containing a slash: on its first real
    run it flagged ``noindex/no-referrer``, which is prose in a sentence, not a
    filename. A guard that cries wolf gets ignored, and this one guards
    against a failure that already cost a whole task once.
    """
    missing = check_spec_paths_exist(
        str(repo),
        "Add rel=noindex/no-referrer to the card footer per "
        "docs/design/card-footer-qr.html",
    )
    assert "docs/design/card-footer-qr.html" in missing
    assert "noindex/no-referrer" not in missing


def test_spec_referenced_paths_strips_unmatched_parenthesis(repo):
    path = repo / "scripts" / "enforce_file_length.py"
    path.parent.mkdir()
    path.write_text("# check\n")

    assert check_spec_paths_exist(
        str(repo), "See (scripts/enforce_file_length.py for the rule."
    ) == []


def test_spec_referenced_paths_does_not_flag_slash_joined_prose(repo):
    assert check_spec_paths_exist(
        str(repo), "Organize the plans/tasks/jobs into separate queues."
    ) == []


def test_spec_referenced_paths_still_flags_missing_nested_file(repo):
    assert check_spec_paths_exist(
        str(repo), "Follow docs/missing/file.md for requirements."
    ) == ["docs/missing/file.md"]


def test_backticked_extensionless_nested_path_is_still_checked(repo):
    assert check_spec_paths_exist(
        str(repo), "Update `snodo/cli/commands` as needed."
    ) == ["snodo/cli/commands"]


def test_check_spec_paths_exist_against_worktree(repo, tmp_path):
    """A file present in the project root but absent from the worktree is
    flagged when the worktree is checked — the untracked-file gap."""
    (repo / "docs").mkdir(exist_ok=True)
    (repo / "docs" / "design").mkdir(exist_ok=True)
    (repo / "docs" / "design" / "card-footer-qr.html").write_text("<html>ref</html>")
    # Untracked: exists in the operator's tree, absent from any worktree.
    # Simulate the worktree as a separate directory that does not have it.
    fake_worktree = tmp_path / "wt"
    fake_worktree.mkdir()
    missing = check_spec_paths_exist(
        str(repo),
        "Implement per docs/design/card-footer-qr.html",
        worktree=str(fake_worktree),
    )
    assert "docs/design/card-footer-qr.html" in missing


def test_check_spec_paths_exist_resolves_package_json_workspace(repo):
    package_file = repo / "app.droptrack.io" / "src" / "views" / "create" / "index.tsx"
    package_file.parent.mkdir(parents=True)
    package_file.write_text("export default function Create() {}\n")
    (repo / "package.json").write_text('{"workspaces": ["app.*"]}\n')

    assert check_spec_paths_exist(str(repo), "Update views/create/index.tsx") == []


def test_check_spec_paths_exist_resolves_pnpm_workspace(repo):
    package_file = repo / "packages" / "api" / "src" / "routes.ts"
    package_file.parent.mkdir(parents=True)
    package_file.write_text("export {}\n")
    (repo / "pnpm-workspace.yaml").write_text("packages:\n  - 'packages/*'\n")

    assert check_spec_paths_exist(str(repo), "Update src/routes.ts") == []


def test_workspace_roots_keep_ambiguous_declared_members_ambiguous(repo):
    for package in ("packages/one", "packages/two"):
        path = repo / package / "src"
        path.mkdir(parents=True)
        (path / "shared.ts").write_text("export {}\n")
    (repo / "package.json").write_text(
        '{"workspaces": {"packages": ["packages/*"]}}\n'
    )

    assert len(workspace_roots(str(repo))) == 5
    assert check_spec_paths_exist(str(repo), "Update src/shared.ts") == ["src/shared.ts"]


def test_quoted_evidence_is_not_a_repository_citation(repo):
    spec = '''Investigate the failure.

```json
{"callback": "https://example.test/hooks/task/result"}
```

The server log said "s3/bucket/task/result.json".
'''

    assert _spec_referenced_paths(spec) == []
    assert check_spec_paths_exist(str(repo), spec) == []


def test_real_citation_outside_quoted_evidence_is_still_guarded(repo):
    missing = check_spec_paths_exist(
        str(repo),
        'Use the repository contract in `src/contracts/result.json`.\n'
        'The log contained "s3/bucket/task/result.json".',
    )

    assert missing == ["src/contracts/result.json"]


def test_framework_paths_keep_special_characters_and_drop_sentence_period():
    spec = (
        "Update app/src/routes/(dashboard)/now/+page.svelte and "
        "app/src/lib/groupSelection.ts. Also update "
        "app/[locale]/blog/[slug]/page.tsx and "
        "app/pages/@admin/users.vue. Do not confuse and/or with a path."
    )

    assert _spec_referenced_paths(spec) == [
        "app/src/routes/(dashboard)/now/+page.svelte",
        "app/src/lib/groupSelection.ts",
        "app/[locale]/blog/[slug]/page.tsx",
        "app/pages/@admin/users.vue",
    ]


def test_non_touch_path_does_not_create_overlap_citation():
    spec = "Do not touch `src/shared.py`; a sibling task owns it."

    assert _spec_referenced_paths(spec) == ["src/shared.py"]
    assert _spec_overlap_paths(spec) == []


def test_prohibited_and_reference_only_paths_do_not_create_overlap(repo):
    spec = (
        "Do not change docs/design, site/tests/visual, "
        "site/src/styles/tokens.css or any approved test: they are the owner's\n"
        "No colour, shadow or gradient literal outside "
        "site/src/styles/tokens.css\n"
        "The site's token file site/src/styles/tokens.css already equals the "
        "reference's tokens block"
    )
    expected = ["site/tests/visual", "site/src/styles/tokens.css"]

    assert _spec_referenced_paths(spec) == expected
    assert _spec_overlap_paths(spec) == []
    assert check_spec_paths_exist(str(repo), spec) == expected


def test_surface_untracked_files_lists_untracked(repo):
    (repo / "untracked.txt").write_text("new")
    (repo / "tracked.txt").write_text("tracked")
    subprocess.run(["git", "add", "tracked.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "tracked"], cwd=repo, check=True)

    untracked = surface_untracked_files(str(repo))
    assert "untracked.txt" in untracked
    assert "tracked.txt" not in untracked


def test_create_worktree_leaves_no_persistent_git_child(repo):
    """The worktree path must not leak a `git cat-file` child into later tests.

    GitPython's default object DB lazily starts a persistent
    ``git cat-file --batch-check`` subprocess on first object read and ends it
    only from ``Repo.__del__`` during a later cyclic-GC pass. `create_worktree`
    reads ``repo.head.commit``, so an unclosed Repo left that child running
    after its test returned — terminated by SIGTERM whenever GC happened to run,
    possibly under another test's process-wide ``patch("os.kill")`` (Fixes #258).
    Opening through ``open_repo`` uses the in-process object DB, so no such
    child exists. This pins the mechanism rather than trusting the guard alone.
    """
    import psutil

    def children():
        return {
            p.pid: " ".join(p.cmdline())
            for p in psutil.Process().children(recursive=True)
            if p.status() != psutil.STATUS_ZOMBIE
        }

    before = children()
    create_worktree(str(repo), "task_leakcheck", "a task that must not leak")

    leaked = {pid: cmd for pid, cmd in children().items() if pid not in before}
    assert not leaked, f"create_worktree leaked child processes: {leaked}"


# === task_branch_is_merged ===

def _init_repo_on_main(root: Path) -> None:
    subprocess.run(["git", "init", "-qb", "main"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=root, check=True)
    (root / "README.md").write_text("init\n")
    subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=root, check=True)


def _make_task_branch_with_work(root: Path) -> str:
    branch = task_branch_name("1.1_x", "Add feature")
    subprocess.run(["git", "checkout", "-qb", branch], cwd=root, check=True)
    (root / "foo.txt").write_text("foo\n")
    subprocess.run(["git", "add", "foo.txt"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "work"], cwd=root, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=root, check=True)
    return branch


def test_task_branch_is_merged_true_after_hand_merge(tmp_path):
    from snodo.infrastructure.worktree import task_branch_is_merged

    root = tmp_path / "proj"
    root.mkdir()
    _init_repo_on_main(root)
    branch = _make_task_branch_with_work(root)
    subprocess.run(["git", "merge", "-q", "--no-ff", "-m", "merge", branch], cwd=root, check=True)

    assert task_branch_is_merged(str(root), "1.1_x", "Add feature") is True


def test_merged_check_and_cleanup_use_target_ref(tmp_path):
    from snodo.infrastructure.worktree import (
        delete_merged_task_branches, task_branch_is_merged,
    )

    root = tmp_path / "proj"
    root.mkdir()
    _init_repo_on_main(root)
    subprocess.run(["git", "checkout", "-qb", "integration"], cwd=root, check=True)
    branch = _make_task_branch_with_work(root)
    # _make_task_branch_with_work checks out main; merge the branch into the
    # integration target and return to main, where it remains unmerged.
    subprocess.run(["git", "checkout", "-q", "integration"], cwd=root, check=True)
    subprocess.run(["git", "merge", "-q", "--no-ff", "-m", "merge", branch], cwd=root, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=root, check=True)

    assert task_branch_is_merged(
        str(root), "1.1_x", "Add feature", target_ref="integration"
    ) is True
    assert delete_merged_task_branches(
        str(root), "1.1_x", target_ref="integration"
    ) == [branch]


def test_task_branch_is_merged_false_when_not_merged(tmp_path):
    from snodo.infrastructure.worktree import task_branch_is_merged

    root = tmp_path / "proj"
    root.mkdir()
    _init_repo_on_main(root)
    _make_task_branch_with_work(root)

    assert task_branch_is_merged(str(root), "1.1_x", "Add feature") is False


def test_task_branch_is_merged_none_when_branch_missing(tmp_path):
    from snodo.infrastructure.worktree import task_branch_is_merged

    root = tmp_path / "proj"
    root.mkdir()
    _init_repo_on_main(root)

    assert task_branch_is_merged(str(root), "1.1_x", "Add feature") is None


def test_planned_spec_paths_recognizes_path_on_following_line():
    assert planned_spec_paths("Create a new module:\n- `src/new_module.py`") == ["src/new_module.py"]


def test_planned_spec_paths_recognizes_creation_bullet_with_path_after():
    assert planned_spec_paths("- Create the command module\n  at `src/commands/new.py`.") == ["src/commands/new.py"]


def test_merge_task_branch_records_new_base_head(repo):
    from snodo.infrastructure.branch_move_journal import is_snodo_move

    branch = task_branch_name("task_journal", "journal feature")
    subprocess.run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
    (repo / "journal.txt").write_text("feature\n")
    subprocess.run(["git", "add", "journal.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "feature"], cwd=repo, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)

    assert merge_task_branch(str(repo), branch) == ("merged", [])
    head_sha = subprocess.check_output(
        ["git", "rev-parse", "main"], cwd=repo, text=True,
    ).strip()

    assert is_snodo_move(str(repo), "main", head_sha, since=0)


def test_merge_task_branch_does_not_record_noop_or_failure(repo, monkeypatch):
    from snodo.infrastructure import branch_move_journal
    from snodo.tools.git import GitError

    recorded = []
    monkeypatch.setattr(branch_move_journal, "record_move", lambda *args: recorded.append(args))
    assert merge_task_branch(str(repo), "main") == ("merged", [])
    assert recorded == []

    with pytest.raises(GitError):
        merge_task_branch(str(repo), "task/does-not-exist")
    assert recorded == []


def test_merge_task_branch_records_while_merge_lock_is_held(repo, monkeypatch):
    from snodo.infrastructure import branch_move_journal
    from snodo.infrastructure.worktree import merge_lock

    branch = task_branch_name("task_locked_record", "locked record")
    subprocess.run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
    (repo / "locked.txt").write_text("feature\n")
    subprocess.run(["git", "add", "locked.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "feature"], cwd=repo, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
    observed = []

    def record(*args):
        observed.append(merge_lock(str(repo)).is_locked)

    monkeypatch.setattr(branch_move_journal, "record_move", record)
    assert merge_task_branch(str(repo), branch) == ("merged", [])
    assert observed == [True]


def test_branch_journal_write_failure_does_not_fail_delivery(repo, monkeypatch):
    from snodo.infrastructure import branch_move_journal

    branch = task_branch_name("task_journal_failure", "journal failure")
    subprocess.run(["git", "checkout", "-qb", branch], cwd=repo, check=True)
    (repo / "journal-failure.txt").write_text("feature\n")
    subprocess.run(["git", "add", "journal-failure.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "feature"], cwd=repo, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
    monkeypatch.setattr(
        branch_move_journal, "record_move",
        lambda *args: (_ for _ in ()).throw(OSError("journal unavailable")),
    )

    assert merge_task_branch(str(repo), branch) == ("merged", [])
    assert (repo / "journal-failure.txt").exists()


# === commit bases ===

def _rev_parse(root: Path, ref: str) -> str:
    return subprocess.check_output(
        ["git", "rev-parse", ref], cwd=root, text=True,
    ).strip()


def _commit_on_new_branch(root: Path, branch: str, filename: str) -> str:
    subprocess.run(["git", "checkout", "-qb", branch], cwd=root, check=True)
    (root / filename).write_text("work\n")
    subprocess.run(["git", "add", filename], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "work"], cwd=root, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=root, check=True)
    return _rev_parse(root, branch)


def test_create_worktree_from_commit_base(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    _init_repo_on_main(root)
    base = _rev_parse(root, "HEAD")
    (root / "later.txt").write_text("later\n")
    subprocess.run(["git", "add", "later.txt"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "later"], cwd=root, check=True)

    wt = create_worktree(
        str(root), "task_commit", "start at commit", base=base,
    )

    assert wt.exists()
    assert not (wt / "later.txt").exists()
    branch = task_branch_name("task_commit", "start at commit")
    assert _rev_parse(root, branch) == base


def test_reuse_worktree_keeps_original_commit_start_point(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    _init_repo_on_main(root)
    base = _rev_parse(root, "HEAD")
    wt = create_worktree(
        str(root), "task_reuse_commit", "keep start", base=base,
    )
    branch = task_branch_name("task_reuse_commit", "keep start")
    (root / "later.txt").write_text("later\n")
    subprocess.run(["git", "add", "later.txt"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "later"], cwd=root, check=True)
    monkeypatch.setenv("SNODO_BASE_BRANCH", "main")

    reused = create_worktree(str(root), "task_reuse_commit", "keep start")

    assert reused == wt
    assert _rev_parse(root, branch) == base


def test_reuse_branch_keeps_original_commit_start_point(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    _init_repo_on_main(root)
    base = _rev_parse(root, "HEAD")
    wt = create_worktree(
        str(root), "task_reuse_branch", "keep branch start", base=base,
    )
    branch = task_branch_name("task_reuse_branch", "keep branch start")
    subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=root, check=True)
    (root / "later.txt").write_text("later\n")
    subprocess.run(["git", "add", "later.txt"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "later"], cwd=root, check=True)
    monkeypatch.setenv("SNODO_BASE_BRANCH", "main")

    reused = create_worktree(str(root), "task_reuse_branch", "keep branch start")

    assert reused == wt
    assert reused.exists()
    assert _rev_parse(root, branch) == base


def test_merged_check_against_commit_target(tmp_path, monkeypatch):
    from snodo.infrastructure.worktree import task_branch_is_merged

    root = tmp_path / "proj"
    root.mkdir()
    _init_repo_on_main(root)
    base = _rev_parse(root, "HEAD")
    branch = _make_task_branch_with_work(root)

    # A branch with work off the commit is not merged into that commit.
    assert task_branch_is_merged(
        str(root), "1.1_x", "Add feature", target_ref=base,
    ) is False

    subprocess.run(["git", "merge", "-q", "--no-ff", "-m", "merge", branch], cwd=root, check=True)
    merge_commit = _rev_parse(root, "HEAD")
    monkeypatch.setenv("SNODO_BASE_BRANCH", merge_commit)

    assert task_branch_is_merged(str(root), "1.1_x", "Add feature") is True


def test_list_task_branches_against_commit_target(tmp_path, monkeypatch):
    from snodo.infrastructure.worktree import list_task_branches

    root = tmp_path / "proj"
    root.mkdir()
    _init_repo_on_main(root)
    merged = task_branch_name("1.1_merged", "Merged task")
    _commit_on_new_branch(root, merged, "merged.txt")
    subprocess.run(["git", "merge", "-q", "--no-ff", "-m", "merge", merged], cwd=root, check=True)
    target = _rev_parse(root, "HEAD")
    unmerged = task_branch_name("2.2_unmerged", "Unmerged task")
    _commit_on_new_branch(root, unmerged, "unmerged.txt")
    monkeypatch.setenv("SNODO_BASE_BRANCH", target)

    available, branches = list_task_branches(str(root))

    assert available
    assert branches["1.1_merged"]["is_merged"] is True
    assert branches["2.2_unmerged"]["is_merged"] is False


def test_empty_change_check_against_commit_target(tmp_path, monkeypatch):
    from snodo.infrastructure.worktree import task_branch_has_no_changes

    root = tmp_path / "proj"
    root.mkdir()
    _init_repo_on_main(root)
    base = _rev_parse(root, "HEAD")
    wt = create_worktree(
        str(root), "task_empty_commit", "empty task", base=base,
    )
    monkeypatch.setenv("SNODO_BASE_BRANCH", base)

    assert task_branch_has_no_changes(
        str(root), "task_empty_commit", "empty task",
    ) is True

    (wt / "work.txt").write_text("work\n")
    subprocess.run(["git", "add", "work.txt"], cwd=wt, check=True)
    subprocess.run(["git", "commit", "-qm", "work"], cwd=wt, check=True)

    assert task_branch_has_no_changes(
        str(root), "task_empty_commit", "empty task",
    ) is False


def test_cleanup_merged_branches_against_commit_target(tmp_path, monkeypatch):
    from snodo.infrastructure.worktree import delete_merged_task_branches

    root = tmp_path / "proj"
    root.mkdir()
    _init_repo_on_main(root)
    merged = task_branch_name("1.1_merged", "Merged task")
    _commit_on_new_branch(root, merged, "merged.txt")
    subprocess.run(["git", "merge", "-q", "--no-ff", "-m", "merge", merged], cwd=root, check=True)
    target = _rev_parse(root, "HEAD")
    unmerged = task_branch_name("2.2_unmerged", "Unmerged task")
    _commit_on_new_branch(root, unmerged, "unmerged.txt")
    monkeypatch.setenv("SNODO_BASE_BRANCH", target)

    assert delete_merged_task_branches(str(root), "1.1_merged") == [merged]
    assert delete_merged_task_branches(str(root), "2.2_unmerged") == []

    branches = _branches(root)
    assert merged not in branches
    assert unmerged in branches


def test_merge_into_commit_target_is_refused_without_changes(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    _init_repo_on_main(root)
    base = _rev_parse(root, "HEAD")
    branch = _make_task_branch_with_work(root)
    branch_head = _rev_parse(root, branch)
    main_head = _rev_parse(root, "main")

    with pytest.raises(GitError) as excinfo:
        merge_task_branch(str(root), branch, target_ref=base)

    message = str(excinfo.value)
    assert base in message
    assert "stays on its branch" in message
    assert "manual merge" in message
    assert _rev_parse(root, branch) == branch_head
    assert _rev_parse(root, "main") == main_head
    assert _current_branch(root) == "main"
    assert branch in _branches(root)
    assert not (root / ".git" / "snodo-branch-move-journal.jsonl").exists()
    assert not (root / ".snodo").exists()
    assert subprocess.check_output(
        ["git", "status", "--porcelain"], cwd=root, text=True,
    ) == ""


def test_merge_into_pinned_commit_base_is_refused(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    _init_repo_on_main(root)
    base = _rev_parse(root, "HEAD")
    branch = _make_task_branch_with_work(root)
    monkeypatch.setenv("SNODO_BASE_BRANCH", base)

    with pytest.raises(GitError) as excinfo:
        merge_task_branch(str(root), branch)

    assert base in str(excinfo.value)
    assert "manual merge" in str(excinfo.value)
    assert branch in _branches(root)


def test_worktree_helpers_refuse_option_like_target_ref(tmp_path):
    from snodo.infrastructure.worktree import (
        delete_merged_task_branches, list_task_branches, task_branch_is_merged,
    )

    root = tmp_path / "proj"
    root.mkdir()
    _init_repo_on_main(root)

    with pytest.raises(GitError, match="target ref"):
        task_branch_is_merged(str(root), "1.1_x", "spec", target_ref="--all")
    with pytest.raises(GitError, match="target ref"):
        delete_merged_task_branches(str(root), "1.1_x", target_ref="-D")
    with pytest.raises(GitError, match="target ref"):
        list_task_branches(str(root), target_ref="--merged")
