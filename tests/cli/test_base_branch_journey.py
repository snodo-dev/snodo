"""Journey tests for a configurable base branch.

FILE: tests/cli/test_base_branch_journey.py

Each test drives one launch base through the whole chain on real temporary
Git repositories: the launch option or protocol field, the environment pin,
the plan integration branch and its worktree, a task worktree, and delivery.
No coder or model is called: the wave driver is replaced with a helper that
exercises the same worktree, merge and delivery helpers against real Git.
"""

import json
import os
import subprocess
from types import SimpleNamespace

import pytest

from snodo.mcp.planner import PlannerMCP
from snodo.tools.git import BASE_BRANCH_ENV
from tests.cli.test_plan_execution import (
    _create_mock_plan,
    _init_git_project,
    plan_project_env as _plan_project_env,
)


@pytest.fixture
def plan_project_env(tmp_path, monkeypatch):
    return _plan_project_env.__wrapped__(tmp_path, monkeypatch)


@pytest.fixture(autouse=True)
def _no_leaked_environment_pins(monkeypatch):
    """Every test starts clean and must leave no pin behind for the next one."""
    for name in (
        BASE_BRANCH_ENV,
        "SNODO_PLAN_INTEGRATION_BRANCH",
        "SNODO_QUEUE_INTEGRATION_BRANCH",
    ):
        monkeypatch.delenv(name, raising=False)
    yield
    assert BASE_BRANCH_ENV not in os.environ, "a test leaked SNODO_BASE_BRANCH"
    assert "SNODO_PLAN_INTEGRATION_BRANCH" not in os.environ
    assert "SNODO_QUEUE_INTEGRATION_BRANCH" not in os.environ


def _git(path, *args):
    return subprocess.run(
        ["git", "-C", str(path), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _rev(project, ref):
    return _git(project, "rev-parse", ref)


def _heads(project):
    raw = _git(project, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads")
    return dict(line.split(" ", 1) for line in raw.splitlines() if line)


def _branch_files(project, branch):
    return set(_git(project, "ls-tree", "-r", "--name-only", branch).splitlines())


def _working_files(path):
    return sorted(
        entry.name for entry in path.iterdir()
        if entry.is_file() and entry.name != ".git"
    )


def _write_protocol(project_dir, *, base_branch=None, delivery="local_merge"):
    execution = [f'  delivery: "{delivery}"']
    if base_branch is not None:
        execution.append(f'  base_branch: "{base_branch}"')
    content = (
        'protocol_id: "journey_base"\n'
        'name: "Journey Base Protocol"\n'
        'version: "1.0.0"\n'
        'initial_mode: "producer"\n'
        'modes:\n'
        '  - mode_id: "producer"\n'
        '    name: "Producer"\n'
        '    tools: ["edit"]\n'
        '    validators: ["quality"]\n'
        'validators:\n'
        '  - validator_id: "quality"\n'
        '    validator_type: "quality"\n'
        '    tooling:\n'
        '      test_command: "true"\n'
        '    criteria: ["Pass"]\n'
        'disagreement_policy: "unanimous"\n'
        'execution:\n'
        + "\n".join(execution)
        + "\n"
    )
    (project_dir / ".snodo" / "protocol.yml").write_text(content)


def _make_plan(project_dir, name):
    planner = PlannerMCP(project_dir)
    _create_mock_plan(planner, name)
    return planner


@pytest.fixture
def journey_repo(plan_project_env):
    """A repo whose remote default is main while release is checked out.

    main and release diverge after the first commit, so confusing the two
    changes which files appear in an integration branch or worktree.
    """
    repo = _init_git_project(plan_project_env)
    try:
        initial = _rev(plan_project_env, "main")
        repo.git.checkout("-b", "release")
        (plan_project_env / "release.txt").write_text("release\n")
        repo.index.add(["release.txt"])
        repo.index.commit("release work")
        release = _rev(plan_project_env, "release")
        repo.git.checkout("main")
        (plan_project_env / "main-only.txt").write_text("main\n")
        repo.index.add(["main-only.txt"])
        repo.index.commit("main work")
        main = _rev(plan_project_env, "main")
        repo.git.update_ref("refs/remotes/origin/main", main)
        repo.git.symbolic_ref("refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        repo.git.checkout("release")
    finally:
        repo.close()
    return SimpleNamespace(initial=initial, main=main, release=release)


def _run_plan_journey(
    project_dir,
    planner,
    monkeypatch,
    plan_name,
    *,
    base_branch=None,
    move_checkout_to=None,
    direct_commit_delivery=False,
):
    """Run a plan through launch, pin, integration, task worktree and delivery.

    The wave driver is replaced so no model is called; inside it the real
    worktree creation, task merge and wave delivery helpers operate on the
    temporary repository.
    """
    from snodo.cli.commands import plan_cmd
    from snodo.cli.commands.run_merge import _deliver_plan_integration
    from snodo.infrastructure.worktree import (
        create_worktree,
        merge_task_branch,
        task_branch_name,
        worktree_dir,
    )
    from snodo.tools.git import resolve_base_branch

    observed = {"pins": []}

    def fake_waves(waves, planner_arg, args, protocol, model, all_waves,
                   interactive, *extra, **kwargs):
        integration = planner_arg.get_status(args.plan)["integration"]
        integration_branch = integration["branch"]
        integration_path = worktree_dir(str(project_dir)) / plan_name / "integration"
        observed["pins"].append(os.environ.get(BASE_BRANCH_ENV))
        if move_checkout_to:
            _git(project_dir, "checkout", move_checkout_to)
            observed["pin_after_move"] = resolve_base_branch(str(project_dir))
        on_wave_start = kwargs.get("on_wave_start")
        if on_wave_start is not None:
            on_wave_start()
        integration = planner_arg.get_status(args.plan)["integration"]
        observed["integration_after_start"] = dict(integration)
        observed["integration_head_after_start"] = _rev(project_dir, integration_branch)
        observed["integration_files_after_start"] = _working_files(integration_path)

        wave = waves[0]
        task_id = wave["tasks"][0]
        wave_id = wave["id"]
        spec_path = (
            planner_arg.plans_dir / args.plan / f"wave_{wave_id}"
            / f"{task_id}_task.md"
        )
        spec = spec_path.read_text()
        task_worktree = create_worktree(
            str(project_dir), task_id, spec, plan_name=args.plan,
        )
        task_branch = task_branch_name(task_id, spec, args.plan)
        observed["worktree"] = {
            "path": task_worktree,
            "branch": task_branch,
            "head": _rev(project_dir, task_branch),
            "files": _working_files(task_worktree),
        }
        (task_worktree / "task-work.txt").write_text("done\n")
        _git(task_worktree, "add", "task-work.txt")
        _git(task_worktree, "commit", "-qm", "task work")
        observed["task_commit"] = _rev(task_worktree, "HEAD")

        outcome, conflicts = merge_task_branch(
            str(project_dir), task_branch, target_ref=integration_branch,
        )
        assert (outcome, conflicts) == ("merged", [])
        observed["integration_head_after_task"] = _rev(project_dir, integration_branch)
        planner_arg.update_status(args.plan, task_id, "completed")

        observed["heads_before_delivery"] = _heads(project_dir)
        on_wave_complete = kwargs.get("on_wave_complete")
        if on_wave_complete is not None:
            observed["delivery_failed"] = on_wave_complete()
        if direct_commit_delivery:
            observed["direct_delivery_result"] = _deliver_plan_integration(
                str(project_dir), integration_branch, args.plan,
                "journey intent", protocol,
                getattr(args, "mode", None) or protocol.initial_mode,
                getattr(args, "audit_log", None),
                integration_path=integration_path,
            )
        observed["heads_after_delivery"] = _heads(project_dir)
        return False

    monkeypatch.setattr("snodo.cli.commands.plan_run._execute_waves", fake_waves)
    observed["result"] = plan_cmd.plan_run(
        plan_name,
        wave=None,
        interactive=False,
        protocol=".snodo/protocol.yml",
        model=None,
        coder=None,
        mode=None,
        module=None,
        verbose=False,
        mock=True,
        retain_worktree=False,
        fresh_start=False,
        no_isolation=False,
        fixture=None,
        base_branch=base_branch,
        token_stats=False,
    )
    observed["heads_after_run"] = _heads(project_dir)
    observed["integration_record"] = planner.get_status(plan_name)["integration"]
    return observed


@pytest.mark.parametrize(
    ("option", "move_checkout_to", "expected_branch", "expected_file", "other_branch", "other_file"),
    [
        (None, None, "main", "main-only.txt", "release", "release.txt"),
        ("release", None, "release", "release.txt", "main", "main-only.txt"),
        ("current", "main", "release", "release.txt", "main", "main-only.txt"),
    ],
)
def test_base_choice_runs_from_launch_through_delivery(
    plan_project_env, journey_repo, monkeypatch, capsys,
    option, move_checkout_to, expected_branch, expected_file,
    other_branch, other_file,
):
    _write_protocol(plan_project_env)
    planner = _make_plan(plan_project_env, "journey_plan")
    expected_sha = getattr(journey_repo, expected_branch)

    observed = _run_plan_journey(
        plan_project_env, planner, monkeypatch, "journey_plan",
        base_branch=option, move_checkout_to=move_checkout_to,
    )

    assert observed["result"] == 0
    assert observed["pins"] == [expected_branch]
    assert observed["integration_after_start"]["base_branch"] == expected_branch
    assert observed["integration_head_after_start"] == expected_sha
    assert expected_file in observed["integration_files_after_start"]
    assert other_file not in observed["integration_files_after_start"]
    assert observed["worktree"]["head"] == expected_sha
    assert expected_file in observed["worktree"]["files"]
    assert other_file not in observed["worktree"]["files"]
    if move_checkout_to:
        assert observed["pin_after_move"] == expected_branch
        assert observed["integration_after_start"]["base_branch"] == expected_branch

    # Delivery goes to the pinned base, not to whatever else is checked out.
    assert "task-work.txt" in _branch_files(plan_project_env, expected_branch)
    assert expected_file in _branch_files(plan_project_env, expected_branch)
    assert "task-work.txt" not in _branch_files(plan_project_env, other_branch)
    assert observed["integration_record"]["base_branch"] == expected_branch
    assert observed["integration_record"]["branch"] in observed["heads_after_run"]
    assert f"Base branch pinned: {expected_branch}" in capsys.readouterr().out
    assert BASE_BRANCH_ENV not in os.environ


@pytest.mark.parametrize(
    ("protocol_base", "option", "expected_branch", "expected_file", "other_file"),
    [
        ("release", None, "release", "release.txt", "main-only.txt"),
        ("release", "main", "main", "main-only.txt", "release.txt"),
    ],
)
def test_protocol_field_selects_base_and_option_overrides_it(
    plan_project_env, journey_repo, monkeypatch, capsys,
    protocol_base, option, expected_branch, expected_file, other_file,
):
    _write_protocol(plan_project_env, base_branch=protocol_base)
    planner = _make_plan(plan_project_env, "protocol_plan")

    observed = _run_plan_journey(
        plan_project_env, planner, monkeypatch, "protocol_plan",
        base_branch=option,
    )

    assert observed["result"] == 0
    assert observed["pins"] == [expected_branch]
    assert observed["integration_record"]["base_branch"] == expected_branch
    assert observed["integration_head_after_start"] == getattr(journey_repo, expected_branch)
    assert expected_file in observed["integration_files_after_start"]
    assert other_file not in observed["integration_files_after_start"]
    assert "task-work.txt" in _branch_files(plan_project_env, expected_branch)
    assert f"Base branch pinned: {expected_branch}" in capsys.readouterr().out
    assert BASE_BRANCH_ENV not in os.environ


def test_commit_sha_base_skips_base_merge_and_stays_on_integration_branch(
    plan_project_env, journey_repo, monkeypatch, capsys,
):
    _write_protocol(plan_project_env)
    planner = _make_plan(plan_project_env, "commit_plan")
    base_sha = journey_repo.initial

    observed = _run_plan_journey(
        plan_project_env, planner, monkeypatch, "commit_plan",
        base_branch=base_sha, direct_commit_delivery=True,
    )

    assert observed["result"] == 0
    assert observed["pins"] == [base_sha]
    assert observed["integration_after_start"]["base_branch"] == base_sha
    assert observed["integration_after_start"]["base_sha"] == base_sha
    assert observed["integration_head_after_start"] == base_sha
    # The later wave's refresh must not merge main's later work into the
    # commit-based integration branch.
    assert "main-only.txt" not in observed["integration_files_after_start"]
    assert "release.txt" not in observed["integration_files_after_start"]
    # Worktree helpers start the task at the commit too.
    assert observed["worktree"]["head"] == base_sha
    assert "main-only.txt" not in observed["worktree"]["files"]
    assert "release.txt" not in observed["worktree"]["files"]

    integration_branch = observed["integration_record"]["branch"]
    assert _rev(plan_project_env, integration_branch) == observed["task_commit"]
    assert "task-work.txt" in _branch_files(plan_project_env, integration_branch)
    assert "main-only.txt" not in _branch_files(plan_project_env, integration_branch)

    # Both wave delivery and the delivery helper leave every branch untouched
    # and print that the work needs a manual merge.
    assert observed["delivery_failed"] is False
    assert observed["direct_delivery_result"] == 0
    assert observed["heads_before_delivery"] == observed["heads_after_delivery"]
    assert observed["heads_after_delivery"] == observed["heads_after_run"]
    assert _rev(plan_project_env, "main") == journey_repo.main
    assert _git(plan_project_env, "rev-list", "--merges", "--all") == ""
    assert integration_branch in observed["heads_after_run"]
    output = capsys.readouterr().out
    assert integration_branch in output
    assert "manual merge" in output
    assert BASE_BRANCH_ENV not in os.environ


def test_queue_run_pins_one_base_for_every_plan_and_refuses_a_different_resume(
    plan_project_env, journey_repo, monkeypatch, capsys,
):
    from snodo.cli.commands.queue_run_cmd import _queue_run
    from snodo.infrastructure.queue_store import QueueStore

    _write_protocol(plan_project_env, delivery="push_branch")
    store = QueueStore(plan_project_env)
    store.list_queues()
    planner = PlannerMCP(plan_project_env)
    for name in ("alpha", "beta"):
        _create_mock_plan(planner, name)
        store.add(name)
    monkeypatch.setattr(
        "snodo.cli.commands.queue_run_cmd.require_project_root",
        lambda: plan_project_env,
    )
    seen = []

    def fail_waves(waves, planner_arg, args, protocol, model, all_waves,
                   interactive, *extra, **kwargs):
        seen.append((args.plan, os.environ.get(BASE_BRANCH_ENV)))
        return True

    monkeypatch.setattr("snodo.cli.commands.plan_run._execute_waves", fail_waves)

    assert _queue_run(non_blocking=True, mock=True, base_branch="release") == 1
    assert seen == [("alpha", "release"), ("beta", "release")]
    assert BASE_BRANCH_ENV not in os.environ
    for name in ("alpha", "beta"):
        integration = planner.get_status(name)["integration"]
        assert integration["base_branch"] == "release"
        assert integration["base_sha"] == journey_repo.release
        assert _rev(plan_project_env, integration["branch"]) == journey_repo.release
        assert "release.txt" in _branch_files(plan_project_env, integration["branch"])

    meta = plan_project_env / ".snodo" / "queue-integration" / "default.json"
    record = json.loads(meta.read_text())
    assert record["branch"] == "queue/default/integration"
    assert record["base_branch"] == "release"
    assert record["base_sha"] == journey_repo.release
    assert capsys.readouterr().out.count("Base branch: release") == 1

    seen.clear()
    assert _queue_run(non_blocking=True, mock=True, base_branch="main") == 1
    assert seen == []
    error = capsys.readouterr().err
    assert "release" in error
    assert "main" in error
    assert "cannot change base" in error
    assert json.loads(meta.read_text())["base_branch"] == "release"
    assert BASE_BRANCH_ENV not in os.environ


def test_launch_pin_does_not_leak_into_the_next_run(
    plan_project_env, journey_repo, monkeypatch,
):
    from snodo.tools.git import resolve_base_branch

    _write_protocol(plan_project_env)
    planner = PlannerMCP(plan_project_env)
    for name in ("first_plan", "second_plan"):
        _create_mock_plan(planner, name)

    first = _run_plan_journey(
        plan_project_env, planner, monkeypatch, "first_plan",
        base_branch="release",
    )
    assert first["result"] == 0
    assert first["pins"] == ["release"]
    assert BASE_BRANCH_ENV not in os.environ
    assert resolve_base_branch(str(plan_project_env)) == "main"

    second = _run_plan_journey(
        plan_project_env, planner, monkeypatch, "second_plan",
        base_branch=None,
    )
    assert second["result"] == 0
    assert second["pins"] == ["main"]
    assert second["integration_after_start"]["base_branch"] == "main"
    assert second["integration_head_after_start"] == journey_repo.main
    assert planner.get_status("second_plan")["integration"]["base_branch"] == "main"
    assert BASE_BRANCH_ENV not in os.environ
