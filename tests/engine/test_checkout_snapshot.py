"""Real-repository tests for primary checkout content snapshots."""

import subprocess
from pathlib import Path

from snodo.engine.checkout_snapshot import compare_checkout_snapshot, take_checkout_snapshot


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "Test")
    (root / "tracked").write_text("base")
    git(root, "add", "tracked")
    git(root, "commit", "-m", "initial")
    return root


def changes(root: Path, baseline) -> tuple[str, ...]:
    result = compare_checkout_snapshot(baseline)
    assert result.available, result.reason
    return result.changed_paths


def test_clean_tree_unchanged(tmp_path):
    root = repo(tmp_path)
    baseline = take_checkout_snapshot(root).snapshot
    assert baseline is not None
    assert changes(root, baseline) == ()


def test_tracked_dirty_and_deleted_changes(tmp_path):
    root = repo(tmp_path)
    baseline = take_checkout_snapshot(root).snapshot
    assert baseline
    (root / "tracked").write_text("one")
    assert changes(root, baseline) == ("tracked",)
    (root / "tracked").write_text("two")
    assert changes(root, baseline) == ("tracked",)
    (root / "tracked").unlink()
    assert changes(root, baseline) == ("tracked",)


def test_untracked_creation_and_removal(tmp_path):
    root = repo(tmp_path)
    baseline = take_checkout_snapshot(root).snapshot
    assert baseline
    file = root / "new.txt"
    file.write_text("new")
    assert changes(root, baseline) == ("new.txt",)
    file.unlink()
    assert changes(root, baseline) == ()


def test_ignored_and_snodo_runtime_excluded_but_plan_is_not(tmp_path):
    root = repo(tmp_path)
    (root / ".gitignore").write_text("ignored\n")
    git(root, "add", ".gitignore")
    git(root, "commit", "-m", "ignore")
    baseline = take_checkout_snapshot(root).snapshot
    assert baseline
    (root / "ignored").write_text("x")
    (root / ".snodo").mkdir()
    runtime_files = (
        ".snodo/audit.log",
        ".snodo/audit.log.2026-w42",
        ".snodo/queues.json",
        ".snodo/.merge.lock",
        ".snodo/plans/p1/status.json",
    )
    for name in runtime_files:
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("runtime")
    (root / "plan.md").write_text("plan")
    assert changes(root, baseline) == ("plan.md",)


def test_git_unavailable_is_explicit(tmp_path, monkeypatch):
    root = repo(tmp_path)
    monkeypatch.setenv("PATH", "")
    result = take_checkout_snapshot(root)
    assert not result.available
    assert result.reason


def test_dirty_baseline_then_further_edit(tmp_path):
    root = repo(tmp_path)
    (root / "tracked").write_text("already dirty")
    baseline = take_checkout_snapshot(root).snapshot
    assert baseline
    (root / "tracked").write_text("changed again")
    assert changes(root, baseline) == ("tracked",)


def test_plan_definitions_are_not_runtime_state(tmp_path):
    root = repo(tmp_path)
    plan = root / ".snodo/plans/p1"
    (plan / "wave_1").mkdir(parents=True)
    (plan / "plan.yml").write_text("name: p1")
    (plan / "wave_1/spec.yml").write_text("tasks: []")
    baseline = take_checkout_snapshot(root).snapshot
    assert baseline
    (plan / "plan.yml").write_text("name: changed")
    (plan / "wave_1/spec.yml").unlink()
    assert changes(root, baseline) == (".snodo/plans/p1/plan.yml", ".snodo/plans/p1/wave_1/spec.yml")


def test_path_cap_is_reported_and_honoured(tmp_path):
    root = repo(tmp_path)
    baseline = take_checkout_snapshot(root).snapshot
    assert baseline
    for name in ("a", "b", "c"):
        (root / name).write_text(name)
    result = compare_checkout_snapshot(baseline, max_paths=2)
    assert result.changed_paths == ("a", "b")
    assert result.truncated


def test_non_repository_is_unavailable(tmp_path):
    result = take_checkout_snapshot(tmp_path)
    assert not result.available
    assert result.reason


def test_git_failure_is_unavailable(tmp_path, monkeypatch):
    root = repo(tmp_path)
    baseline = take_checkout_snapshot(root).snapshot
    assert baseline
    git_dir = root / ".git"
    # Removing repository metadata makes the subsequent GitPython operation fail.
    import shutil
    shutil.rmtree(git_dir)
    result = compare_checkout_snapshot(baseline)
    assert not result.available
    assert result.reason


def test_protocol_definition_is_watched(tmp_path):
    root = repo(tmp_path)
    protocol = root / ".snodo/protocol.yml"
    protocol.parent.mkdir()
    protocol.write_text("version: 1")
    baseline = take_checkout_snapshot(root).snapshot
    assert baseline
    protocol.write_text("version: 2")
    assert changes(root, baseline) == (".snodo/protocol.yml",)


def test_journaled_branch_head_move_is_ignored_but_content_is_not(tmp_path):
    from snodo.infrastructure.branch_move_journal import record_move

    root = repo(tmp_path)
    baseline = take_checkout_snapshot(root).snapshot
    assert baseline
    (root / "tracked").write_text("delivered")
    git(root, "add", "tracked")
    git(root, "commit", "-m", "snodo delivery")
    record_move(root, git_output(root, "symbolic-ref", "--short", "HEAD"), git_output(root, "rev-parse", "HEAD"))
    (root / "tracked").write_text("additional uncommitted edit")
    assert changes(root, baseline) == ("tracked",)


def test_plain_branch_head_move_is_reported(tmp_path):
    root = repo(tmp_path)
    baseline = take_checkout_snapshot(root).snapshot
    assert baseline
    (root / "next").write_text("plain commit")
    git(root, "add", "next")
    git(root, "commit", "-m", "plain commit")
    assert changes(root, baseline) == ("<HEAD>",)


def test_detached_head_move_is_not_excused_by_journal(tmp_path):
    from snodo.infrastructure.branch_move_journal import record_move

    root = repo(tmp_path)
    baseline = take_checkout_snapshot(root).snapshot
    assert baseline
    (root / "next").write_text("detached commit")
    git(root, "add", "next")
    git(root, "commit", "-m", "detached commit")
    head = git_output(root, "rev-parse", "HEAD")
    record_move(root, "master", head)
    git(root, "checkout", "--detach", "HEAD")
    assert changes(root, baseline) == ("<HEAD>",)


def git_output(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True).stdout.strip()


def test_named_plan_snapshot_ignores_other_plan_authored_files(tmp_path):
    root = repo(tmp_path)
    plans = root / ".snodo/plans"
    own = plans / "directory-own"
    other = plans / "other"
    for directory, declared in ((own, "declared-own"), (other, "other")):
        wave = directory / "wave_1"
        wave.mkdir(parents=True)
        (directory / "plan.yml").write_text(f"name: {declared}\n")
        (wave / "spec.yml").write_text("tasks: []\n")
    protocol = root / ".snodo/protocol.yml"
    protocol.write_text("version: 1\n")
    baseline = take_checkout_snapshot(root, plan_name="declared-own").snapshot
    assert baseline and baseline.running_plan == "directory-own"
    (plans / "new-plan").mkdir()
    (plans / "new-plan/plan.yml").write_text("name: new\n")
    (other / "wave_1/spec.yml").write_text("tasks: [other]\n")
    assert changes(root, baseline) == ()
    (own / "wave_1/spec.yml").write_text("tasks: [own]\n")
    assert changes(root, baseline) == (".snodo/plans/directory-own/wave_1/spec.yml",)
    protocol.write_text("version: 2\n")
    assert changes(root, baseline) == (".snodo/plans/directory-own/wave_1/spec.yml", ".snodo/protocol.yml")
    (root / "tracked").write_text("source changed")
    assert "tracked" in changes(root, baseline)


def test_unknown_plan_watches_all_plans_and_parent_reference_is_unknown(tmp_path):
    root = repo(tmp_path)
    plan = root / ".snodo/plans/x"
    (plan / "wave_1").mkdir(parents=True)
    (plan / "plan.yml").write_text("name: x\n")
    spec = plan / "wave_1/spec.yml"
    spec.write_text("tasks: []\n")
    baseline = take_checkout_snapshot(root, plan_name="../x").snapshot
    assert baseline and baseline.running_plan is None
    spec.write_text("tasks: [changed]\n")
    assert changes(root, baseline) == (".snodo/plans/x/wave_1/spec.yml",)


def test_plan_prefix_sibling_is_ignored_without_hiding_running_plan(tmp_path):
    root = repo(tmp_path)
    for name in ("x", "x2"):
        directory = root / ".snodo/plans" / name
        (directory / "wave_1").mkdir(parents=True)
        (directory / "plan.yml").write_text(f"name: {name}\n")
        (directory / "wave_1/spec.yml").write_text("tasks: []\n")
    baseline = take_checkout_snapshot(root, plan_name="x").snapshot
    assert baseline and baseline.running_plan == "x"
    (root / ".snodo/plans/x2/wave_1/spec.yml").write_text("ignored sibling\n")
    assert changes(root, baseline) == ()
    (root / ".snodo/plans/x/wave_1/spec.yml").write_text("own changed\n")
    assert changes(root, baseline) == (".snodo/plans/x/wave_1/spec.yml",)


def test_commit_of_other_plan_files_is_not_a_head_escape(tmp_path):
    root = repo(tmp_path)
    for name, declared in (("running", "running"), ("other", "other")):
        plan = root / ".snodo/plans" / name
        (plan / "wave_1").mkdir(parents=True)
        (plan / "plan.yml").write_text(f"name: {declared}\n")
        (plan / "wave_1/spec.yml").write_text("tasks: []\n")
    baseline = take_checkout_snapshot(root, plan_name="running").snapshot
    assert baseline
    git(root, "add", ".snodo/plans/other")
    git(root, "commit", "-m", "operator plan")
    assert changes(root, baseline) == ()


def test_commit_of_other_plan_and_source_is_a_head_escape(tmp_path):
    root = repo(tmp_path)
    for name, declared in (("running", "running"), ("other", "other")):
        plan = root / ".snodo/plans" / name
        (plan / "wave_1").mkdir(parents=True)
        (plan / "plan.yml").write_text(f"name: {declared}\n")
        (plan / "wave_1/spec.yml").write_text("tasks: []\n")
    baseline = take_checkout_snapshot(root, plan_name="running").snapshot
    assert baseline
    git(root, "add", ".snodo/plans/other")
    (root / "source.py").write_text("source\n")
    git(root, "add", "source.py")
    git(root, "commit", "-m", "operator changes")
    assert "<HEAD>" in changes(root, baseline)


def test_commit_touching_running_plan_wave_is_a_head_escape(tmp_path):
    root = repo(tmp_path)
    running = root / ".snodo/plans/running"
    other = root / ".snodo/plans/other"
    for plan, name in ((running, "running"), (other, "other")):
        (plan / "wave_1").mkdir(parents=True)
        (plan / "plan.yml").write_text(f"name: {name}\n")
        (plan / "wave_1/spec.yml").write_text("tasks: []\n")
    baseline = take_checkout_snapshot(root, plan_name="running").snapshot
    assert baseline
    git(root, "add", ".snodo/plans/running/wave_1/spec.yml")
    git(root, "commit", "-m", "change running plan")
    assert "<HEAD>" in changes(root, baseline)


def test_undeterminable_head_diff_is_a_head_escape(tmp_path, monkeypatch):
    from git import GitCommandError
    from snodo.engine import checkout_snapshot

    root = repo(tmp_path)
    baseline = take_checkout_snapshot(root).snapshot
    assert baseline
    (root / "next").write_text("commit\n")
    git(root, "add", "next")
    git(root, "commit", "-m", "commit")
    original_open_repo = checkout_snapshot.open_repo

    class RepoProxy:
        def __init__(self, wrapped):
            self._wrapped = wrapped
            self.head = wrapped.head
            self.git = self

        def status(self, *args, **kwargs):
            return self._wrapped.git.status(*args, **kwargs)

        def diff(self, *args, **kwargs):
            raise GitCommandError("diff", 1)

        def __getattr__(self, name):
            return getattr(self._wrapped, name)

    monkeypatch.setattr(checkout_snapshot, "open_repo", lambda *a, **kw: RepoProxy(original_open_repo(*a, **kw)))
    assert "<HEAD>" in changes(root, baseline)


def test_owned_paths_filter_dirty_changes_and_component_boundaries(tmp_path):
    root = repo(tmp_path)
    baseline = take_checkout_snapshot(root).snapshot
    assert baseline
    for name in ("alpha/own", "alphabet/other", "unrelated"):
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("changed")
    assert compare_checkout_snapshot(baseline, owned_paths=["alpha\\"]).changed_paths == ("alpha/own",)
    assert compare_checkout_snapshot(baseline, owned_paths=["unrelated"]).changed_paths == ("unrelated",)
    assert compare_checkout_snapshot(baseline, owned_paths=[]).changed_paths == changes(root, baseline)
    assert changes(root, baseline) == ("alpha/own", "alphabet/other", "unrelated")


def test_owned_paths_filter_head_moves(tmp_path):
    root = repo(tmp_path)
    baseline = take_checkout_snapshot(root).snapshot
    assert baseline
    (root / "alphabet").mkdir()
    (root / "alphabet/file").write_text("unrelated")
    git(root, "add", "alphabet")
    git(root, "commit", "-m", "unrelated")
    assert compare_checkout_snapshot(baseline, owned_paths=["alpha"]).changed_paths == ()
    assert compare_checkout_snapshot(baseline, owned_paths=[]).changed_paths == ("<HEAD>",)
    (root / "alpha").mkdir()
    (root / "alpha/file").write_text("owned")
    git(root, "add", "alpha")
    git(root, "commit", "-m", "owned")
    assert compare_checkout_snapshot(baseline, owned_paths=["alpha"]).changed_paths == ("<HEAD>",)


def test_owned_paths_preserve_exclusions_and_filter_before_cap(tmp_path):
    root = repo(tmp_path)
    baseline = take_checkout_snapshot(root).snapshot
    assert baseline
    for name in ("a", "b", "z/owned", ".snodo/runtime"):
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("changed")
    result = compare_checkout_snapshot(baseline, max_paths=1, owned_paths=["z", ".snodo"])
    assert result.changed_paths == ("z/owned",)
    assert not result.truncated
