"""Tests for plan execution path (_run_plan and snodo run --plan).

FILE: tests/cli/test_plan_execution.py (Fixes #44)

Covers:
- Full plan execution path (PlannerMCP + plan decomposition + _run_plan).
- Multi-wave sequential execution and wave dependencies.
- Resume execution for completed tasks and waves.
- Wave filtering (--wave <id>).
- Failure modes: missing spec file, task execution failure, dependency blocking,
  invalid wave filter, planner error, missing protocol.
"""

import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from snodo.mcp.planner import PlannerMCP

from snodo.cli.commands.plan_run import _run_fixture, _run_plan
from snodo.cli.commands.run_merge import _deliver_plan_integration
from snodo.cli.main import main


def test_blocked_plan_guidance_names_retry_budget_reset(tmp_path, capsys):
    from snodo.cli.commands.plan_delivery import print_blocked_plan_outcome

    print_blocked_plan_outcome(
        tmp_path,
        "blocked",
        {"waves": []},
        {"1.1_stuck": "blocked"},
        None,
    )

    guidance = capsys.readouterr().out
    assert (
        "snodo plan add-task blocked 1.1_stuck --spec-file "
        f"{tmp_path}/.snodo/plans/blocked/wave_1/1.1_stuck_task.md --replace"
    ) in guidance
    assert "generate_spec with replace=true" in guidance
    assert "Changing the spec file by hand is not used and gives no new tries" in guidance


def test_remote_branch_matches_only_when_remote_points_at_delivered_commit():
    from snodo.cli.commands.plan_run import _remote_branch_matches

    class Git:
        output = ""

        def ls_remote(self, remote, branch):
            assert (remote, branch) == ("origin", "plan/integration")
            return self.output

    class Repo:
        git = Git()

    repo = Repo()
    repo.git.output = "abc123\trefs/heads/plan/integration\n"
    assert _remote_branch_matches(repo, "origin", "plan/integration", "abc123")
    assert not _remote_branch_matches(repo, "origin", "plan/integration", "def456")
    repo.git.output = "def456\trefs/heads/plan/integration\n"
    assert not _remote_branch_matches(repo, "origin", "plan/integration", "abc123")


def test_matching_remote_does_not_skip_change_request_creation(monkeypatch, tmp_path):
    """A remote SHA match is not evidence that a review request exists."""
    from snodo.cli.commands import plan_delivery

    class Repo:
        heads = {"plan/demo/integration"}

        class git:
            @staticmethod
            def ls_remote(*_args):
                return "abc123\trefs/heads/plan/demo/integration"

        @staticmethod
        def commit(_branch):
            return SimpleNamespace(hexsha="abc123")

    class RepoContext:
        def __enter__(self):
            return Repo()

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(plan_delivery, "open_repo", lambda *_args: RepoContext())
    monkeypatch.setattr(plan_delivery, "worktree_dir", lambda *_args: tmp_path)
    calls = []
    monkeypatch.setattr(
        plan_delivery, "_deliver_plan_integration",
        lambda *args, **kwargs: calls.append((args, kwargs)) or 0,
    )
    protocol = SimpleNamespace(
        delivery_for=lambda _mode: "change_request",
        execution=SimpleNamespace(delivery_remote="origin"),
    )

    assert not plan_delivery.deliver_healthy_plan_wave(
        str(tmp_path), "plan/demo/integration", "demo", {}, protocol, "producer", None,
    )
    assert len(calls) == 1


@pytest.fixture
def plan_project_env(tmp_path, monkeypatch):
    """Fixture creating a valid project root with protocol and initialized PlannerMCP."""
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    snodo_dir = project_dir / ".snodo"
    snodo_dir.mkdir()

    protocol_content = """
protocol_id: "test_plan_p"
name: "Test Plan Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
    tools: ["edit"]
    validators: ["quality"]
validators:
  - validator_id: "quality"
    validator_type: "quality"
    tooling:
      test_command: "pytest"
    criteria: ["Pass quality"]
disagreement_policy: "unanimous"
""".strip()
    (snodo_dir / "protocol.yml").write_text(protocol_content)

    tests_dir = project_dir / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_dummy.py").write_text("def test_pass(): pass\n")
    (project_dir / "conftest.py").write_text(
        "import sys, builtins\n"
        "from pathlib import Path\n"
        "src_path = Path(__file__).parent / 'src'\n"
        "sys.path.insert(0, str(src_path))\n"
        "try:\n"
        "    from hello import hello\n"
        "    builtins.hello = hello\n"
        "except Exception:\n"
        "    pass\n"
    )

    monkeypatch.chdir(project_dir)
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: str(project_dir))
    return project_dir


def _create_mock_plan(planner: PlannerMCP, name: str = "feature_plan"):
    """Helper to create a plan with wave files on disk."""
    import json

    import yaml

    plan_dir = planner.plans_dir / name
    plan_dir.mkdir(parents=True, exist_ok=True)

    plan_data = {
        "name": name,
        "intent": "Build feature plan",
        "waves": [
            {
                "id": "1",
                "tasks": ["task_1_1"],
                "depends_on": [],
            },
            {
                "id": "2",
                "tasks": ["task_2_1"],
                "depends_on": ["1"],
            },
        ],
    }
    status_data = {
        "plan_name": name,
        "tasks": {
            "task_1_1": {"status": "pending"},
            "task_2_1": {"status": "pending"},
        },
    }

    (plan_dir / "plan.yml").write_text(yaml.dump(plan_data))
    (plan_dir / "status.json").write_text(json.dumps(status_data, indent=2))

    wave1_dir = plan_dir / "wave_1"
    wave1_dir.mkdir(parents=True, exist_ok=True)
    (wave1_dir / "task_1_1_task.md").write_text("Spec for task 1.1")

    wave2_dir = plan_dir / "wave_2"
    wave2_dir.mkdir(parents=True, exist_ok=True)
    (wave2_dir / "task_2_1_task.md").write_text("Spec for task 2.1")

    return name, plan_data, status_data


def test_full_plan_execution_happy_path(plan_project_env, capsys):
    """Happy path: _run_plan executes wave 1 and wave 2 to completion under --mock."""
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "happy_plan")

    args = SimpleNamespace(
        protocol=".snodo/protocol.yml",
        model=None,
        plan=plan_name,
        wave=None,
        mock=True,
        interactive=False,
        no_isolation=True,
    )

    result = _run_plan(args)
    assert result == 0

    status = planner.get_status(plan_name)
    assert status["tasks"]["task_1_1"]["status"] == "completed"
    assert status["tasks"]["task_2_1"]["status"] == "completed"

    out = capsys.readouterr().out
    assert "Plan: happy_plan" in out
    assert "Plan progress: 2/2 completed" in out


def test_plan_run_prints_job_usage_after_progress(plan_project_env, capsys, monkeypatch):
    """The plan's own job usage is summarized after progress, including retries."""
    import json

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "usage_plan")
    job_id = "j_planusage"
    monkeypatch.setenv("SNODO_JOB_ID", job_id)
    state_path = plan_project_env / ".snodo" / "jobs" / job_id / "state.json"
    state_path.parent.mkdir(parents=True)
    state_path.write_text(json.dumps({"usage": [
        {"role": "validator:quality", "input_tokens": 10, "output_tokens": 2},
        {"role": "coder", "input_tokens": 20, "output_tokens": 4},
        {"role": "validator:quality", "input_tokens": 3, "output_tokens": 1, "failed": True},
    ]}))

    with patch("snodo.cli.commands.run_cmd._execute_task", return_value=0):
        result = _run_plan(_make_plan_args(plan_name, token_stats=True))

    assert result == 0
    out = capsys.readouterr().out
    progress = out.index("Plan progress: 2/2 completed")
    validator = out.index("validator:quality: 13 | 3")
    coder = out.index("coder: 20 | 4")
    total = out.index("total: 33 | 7")
    assert progress < validator < coder < total


def test_plan_run_without_job_usage_keeps_progress_and_exit_code(
    plan_project_env, capsys, monkeypatch
):
    import json
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "no_usage_plan")
    job_id = "j_nousage"
    monkeypatch.setenv("SNODO_JOB_ID", job_id)
    state_path = plan_project_env / ".snodo" / "jobs" / job_id / "state.json"
    state_path.parent.mkdir(parents=True)
    state_path.write_text(json.dumps({"usage": [{"role": "coder", "input_tokens": 1, "output_tokens": 1}]}))

    with patch("snodo.cli.commands.run_cmd._execute_task", return_value=0):
        result = _run_plan(_make_plan_args(plan_name))

    assert result == 0
    out = capsys.readouterr().out
    assert "Plan progress: 2/2 completed" in out
    assert "Usage: role | input tokens" not in out
    assert "coder: 1 | 1" not in out


def test_plan_run_usage_does_not_change_failure_exit_code(plan_project_env, capsys, monkeypatch):
    import json

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "failed_usage_plan")
    job_id = "j_failedusage"
    monkeypatch.setenv("SNODO_JOB_ID", job_id)
    state_path = plan_project_env / ".snodo" / "jobs" / job_id / "state.json"
    state_path.parent.mkdir(parents=True)
    state_path.write_text(json.dumps({"usage": [
        {"role": "coder", "input_tokens": 1, "output_tokens": 1},
    ]}))

    with patch("snodo.cli.commands.run_cmd._execute_task", return_value=1):
        result = _run_plan(_make_plan_args(plan_name, token_stats=True))

    assert result == 1
    out = capsys.readouterr().out
    assert "Plan progress: 0/2 completed" in out
    assert "coder: 1 | 1" in out


def test_benchmark_fixture_repeated_runs_start_from_same_state(plan_project_env):
    """Each fixture run gets a fresh clone, while the fixture stays untouched."""
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "benchmark_plan")
    subprocess.run(["git", "init", "-q"], cwd=plan_project_env, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=plan_project_env, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=plan_project_env, check=True)
    subprocess.run(["git", "add", "."], cwd=plan_project_env, check=True)
    subprocess.run(["git", "commit", "-qm", "fixture"], cwd=plan_project_env, check=True)
    source_status = (plan_project_env / ".snodo" / "plans" / plan_name / "status.json").read_text()

    args = SimpleNamespace(
        protocol=".snodo/protocol.yml",
        model=None,
        plan=plan_name,
        wave=None,
        mock=True,
        interactive=False,
        no_isolation=True,
        fixture=str(plan_project_env),
    )
    seen = []

    def execute_task(_args, _protocol, task, _model):
        marker = Path.cwd() / f"run-marker-{task.id}"
        seen.append(marker.exists())
        marker.write_text("mutated by run")
        return 0

    with patch("snodo.infrastructure.paths.require_project_root", side_effect=lambda: str(Path.cwd())):
        with patch("snodo.cli.commands.run_cmd._execute_task", side_effect=execute_task):
            assert _run_fixture(args) == 0
            assert _run_fixture(args) == 0

    assert seen == [False, False, False, False]
    assert not list(plan_project_env.glob("run-marker-*"))
    assert (plan_project_env / ".snodo" / "plans" / plan_name / "status.json").read_text() == source_status


def test_plan_resume_skips_completed_tasks(plan_project_env, capsys):
    """Resume execution: completed tasks in previous run are skipped."""
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "resume_plan")

    # Mark task_1_1 as completed
    planner.update_status(plan_name, "task_1_1", "completed")

    args = SimpleNamespace(
        protocol=".snodo/protocol.yml",
        model=None,
        plan=plan_name,
        wave=None,
        mock=True,
        interactive=False,
        no_isolation=True,
    )

    result = _run_plan(args)
    assert result == 0

    out = capsys.readouterr().out
    assert "[task_1_1] skipped (completed)" in out
    assert "[task_2_1] executing..." in out

    status = planner.get_status(plan_name)
    assert status["tasks"]["task_2_1"]["status"] == "completed"


def test_plan_wave_filtering(plan_project_env, capsys):
    """Wave filtering (--wave 1) executes only wave 1 tasks."""
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "wave_filter_plan")

    args = SimpleNamespace(
        protocol=".snodo/protocol.yml",
        model=None,
        plan=plan_name,
        wave="1",
        mock=True,
        interactive=False,
        no_isolation=True,
    )

    result = _run_plan(args)
    assert result == 0

    status = planner.get_status(plan_name)
    assert status["tasks"]["task_1_1"]["status"] == "completed"
    assert status["tasks"]["task_2_1"]["status"] == "pending"


@pytest.mark.parametrize("delivery", ["local_merge", "push_branch", "change_request"])
def test_plan_delivery_uses_configured_delivery_and_plan_content(plan_project_env, delivery):
    protocol = MagicMock()
    protocol.delivery_for.return_value = delivery
    protocol.execution.delivery_remote = "upstream"
    protocol.metadata = {"provider": "test"}
    protocol.validators = []
    with patch("snodo.cli.commands.run_merge._merge_on_success", return_value=(0, False, "branch")) as deliver:
        with patch("git.Repo") as repo_cls:
            repo_cls.return_value.__enter__.return_value.commit.return_value.hexsha = "a" * 40
            with patch("snodo.infrastructure.worktree.worktree_dir", return_value=plan_project_env / "unused"):
                assert _deliver_plan_integration(
                str(plan_project_env), "plan/demo/integration", "demo", "Build a demo",
                protocol, "producer", MagicMock(),
            ) == 0
    kwargs = deliver.call_args.kwargs
    assert kwargs["delivery"] == delivery
    assert kwargs["remote"] == "upstream"
    assert kwargs["branch_override"] == "plan/demo/integration"
    assert kwargs["change_request_content"] == (
        "Deliver plan: demo", "Plan: demo\n\nIntent: Build a demo",
    )


def test_plan_delivery_failure_uses_unmerged_exit_code(plan_project_env):
    protocol = MagicMock()
    protocol.delivery_for.return_value = "push_branch"
    with patch("snodo.cli.commands.run_merge._merge_on_success", return_value=(1, True, None)):
        with patch("git.Repo") as repo_cls:
            repo_cls.return_value.__enter__.return_value.commit.return_value.hexsha = "a" * 40
            assert _deliver_plan_integration(
                str(plan_project_env), "plan/demo/integration", "demo", "intent",
                protocol, "producer", MagicMock(),
            ) == 2


def test_local_plan_delivery_records_only_changed_plan_directory(plan_project_env):
    from git import Repo

    from snodo.cli.commands.run_merge import _commit_plan_record

    repo = Repo.init(plan_project_env)
    repo.config_writer().set_value("user", "name", "Test").release()
    repo.config_writer().set_value("user", "email", "test@example.com").release()
    (plan_project_env / "base.txt").write_text("base\n")
    repo.index.add(["base.txt"])
    repo.index.commit("base")
    record = plan_project_env / ".snodo" / "plans" / "demo"
    record.mkdir(parents=True)
    (record / "plan.yml").write_text("name: demo\n")
    (plan_project_env / "unrelated.txt").write_text("leave me\n")

    _commit_plan_record(str(plan_project_env), "demo")

    assert repo.head.commit.message.strip() == "chore: record plan demo"
    assert {item.path for item in repo.head.commit.tree.traverse() if item.type == "blob"} == {
        "base.txt", ".snodo/plans/demo/plan.yml",
    }
    assert "unrelated.txt" in repo.untracked_files
    first_commit = repo.head.commit.hexsha
    _commit_plan_record(str(plan_project_env), "demo")
    assert repo.head.commit.hexsha == first_commit


def test_plan_local_delivery_cleans_directory_identity_not_authored_name(plan_project_env):
    from git import Repo

    from snodo.infrastructure.worktree import worktree_dir

    root = Repo.init(plan_project_env)
    root.config_writer().set_value("user", "name", "Test").release()
    root.config_writer().set_value("user", "email", "test@example.com").release()
    (plan_project_env / "base.txt").write_text("base\n")
    root.index.add(["base.txt"])
    base = root.index.commit("base").hexsha

    actual_path = worktree_dir(str(plan_project_env)) / "directory-plan" / "integration"
    actual_path.parent.mkdir(parents=True)
    root.git.worktree("add", "-b", "plan/directory-plan/integration", str(actual_path), base)
    unrelated_path = worktree_dir(str(plan_project_env)) / "authored-name" / "integration"
    unrelated_path.parent.mkdir(parents=True)
    root.git.worktree("add", "-b", "plan/authored-name/integration", str(unrelated_path), base)
    root.close()

    protocol = MagicMock()
    protocol.delivery_for.return_value = "local_merge"
    protocol.execution.delivery_remote = "origin"
    protocol.metadata = {}
    protocol.validators = []
    from snodo.infrastructure.audit import AuditLog
    audit_log = AuditLog(str(plan_project_env / ".snodo" / "audit.log"))
    audit_log.append_event("verification_executed", {
        "op": "verification_executed", "task_ref": "authored-name",
        "validator_id": "quality", "returncode": 0,
        "commit": base, "outcome": "pass", "command": "true",
    })

    assert _deliver_plan_integration(
        str(plan_project_env), "plan/directory-plan/integration", "authored-name", "intent",
        protocol, "producer", audit_log, integration_path=actual_path,
    ) == 0

    with Repo(str(plan_project_env)) as repo:
        assert "plan/directory-plan/integration" not in repo.heads
        assert "plan/authored-name/integration" in repo.heads
        registered = repo.git.worktree("list", "--porcelain")
    assert str(actual_path) not in registered
    assert str(unrelated_path) in registered


@pytest.mark.parametrize("delivery", ["local_merge", "push_branch", "change_request"])
def test_plan_delivery_verifies_integration_head_before_delivery(plan_project_env, delivery):
    """The exact combined plan commit is verified and its audit event gates delivery."""
    from git import Repo

    from snodo.infrastructure.audit import AuditLog

    plan_name = "verified_plan"
    root_repo = Repo.init(plan_project_env)
    root_repo.config_writer().set_value("user", "name", "Test").release()
    root_repo.config_writer().set_value("user", "email", "test@example.com").release()
    (plan_project_env / "base.txt").write_text("base\n")
    root_repo.index.add(["base.txt"])
    base_commit = root_repo.index.commit("base").hexsha
    integration_path = plan_project_env / plan_name / "integration"
    integration_path.parent.mkdir()
    root_repo.git.worktree("add", "-b", "plan/verified/integration", str(integration_path), base_commit)
    repo = Repo(integration_path)
    (integration_path / "combined.txt").write_text("combined task output\n")
    repo.index.add(["combined.txt"])
    integration_commit = repo.index.commit("integration merge").hexsha
    repo.close()
    root_repo.close()
    audit_log = AuditLog(str(plan_project_env / ".snodo" / "audit.log"))
    protocol = MagicMock()
    protocol.delivery_for.return_value = delivery
    protocol.execution.delivery_remote = "upstream"
    protocol.metadata = {}
    protocol.validators = [SimpleNamespace(validator_type="quality", validator_id="quality", tooling={
        "test_command": "true",
    })]

    def deliver(*args, **kwargs):
        assert kwargs["delivery"] == delivery
        matching = [
            event for event in audit_log.get_history("verification_executed")
            if event.data.get("commit") == integration_commit
            and event.data.get("outcome") == "pass"
        ]
        assert matching
        return 0, False, "integration"

    with patch("snodo.infrastructure.worktree.worktree_dir", return_value=plan_project_env), \
         patch("snodo.cli.commands.run_merge._merge_on_success", side_effect=deliver):
        assert _deliver_plan_integration(
            str(plan_project_env), "plan/verified/integration", plan_name, "combine tasks",
            protocol, "producer", audit_log,
        ) == 0


def test_plan_delivery_refuses_branch_moved_after_verification(tmp_path):
    """A newer integration tip is never merged after the old head was verified."""
    from git import Repo

    from snodo.cli.commands.run_merge import _deliver_plan_integration
    from snodo.infrastructure.audit import AuditLog

    root = tmp_path / "project"
    root.mkdir()
    repo = Repo.init(root)
    repo.config_writer().set_value("user", "name", "Test").release()
    repo.config_writer().set_value("user", "email", "test@example.com").release()
    (root / "base.txt").write_text("base\n")
    repo.index.add(["base.txt"])
    repo.index.commit("base")
    branch = "plan/moved/integration"
    (root / "verified.txt").write_text("verified\n")
    repo.index.add(["verified.txt"])
    verified = repo.index.commit("verified head").hexsha
    repo.git.branch(branch, verified)
    audit = AuditLog(str(tmp_path / "audit.log"))
    protocol = MagicMock()
    protocol.delivery_for.return_value = "local_merge"
    protocol.execution.delivery_remote = "origin"
    protocol.metadata = {}
    protocol.validators = [SimpleNamespace(validator_type="quality", tooling={"test_command": "true"})]

    class MovingValidator:
        def __init__(self, *_args, **_kwargs):
            pass

        def evaluate(self, context):
            context.audit_log.append_event("verification_executed", {
                "op": "verification_executed", "task_ref": context.task_id,
                "validator_id": "quality", "returncode": 0,
                "commit": verified, "outcome": "pass", "command": "true",
            })
            (root / "later.txt").write_text("later\n")
            repo.index.add(["later.txt"])
            advanced = repo.index.commit("advanced after verification").hexsha
            repo.git.update_ref(f"refs/heads/{branch}", advanced)

    with patch("snodo.validators.quality.QualityValidator", MovingValidator):
        result = _deliver_plan_integration(
            str(root), branch, "moved", "intent", protocol, "producer", audit,
            integration_path=root,
        )
    assert result == 2
    assert audit.get_history("verification_executed")[-1].data["commit"] == verified
    assert audit.get_history("unverified_merge_blocked")
    assert len(repo.head.commit.parents) == 1
    repo.close()


def test_plan_delivery_failed_integration_verification_blocks_gate(plan_project_env):
    """A failed test command on the integration head reaches the normal refusal path."""
    from git import Repo

    from snodo.infrastructure.audit import AuditLog

    root_repo = Repo.init(plan_project_env)
    root_repo.config_writer().set_value("user", "name", "Test").release()
    root_repo.config_writer().set_value("user", "email", "test@example.com").release()
    (plan_project_env / "base.txt").write_text("base\n")
    root_repo.index.add(["base.txt"])
    base_commit = root_repo.index.commit("base").hexsha
    integration_path = plan_project_env / "failed_plan" / "integration"
    integration_path.parent.mkdir()
    root_repo.git.worktree("add", "-b", "plan/failed/integration", str(integration_path), base_commit)
    repo = Repo(integration_path)
    (integration_path / "combined.txt").write_text("combined task output\n")
    repo.index.add(["combined.txt"])
    integration_commit = repo.index.commit("integration merge").hexsha
    repo.close()
    root_repo.close()
    audit_log = AuditLog(str(plan_project_env / ".snodo" / "audit.log"))
    protocol = MagicMock()
    protocol.delivery_for.return_value = "push_branch"
    protocol.execution.delivery_remote = "upstream"
    protocol.metadata = {}
    protocol.validators = [SimpleNamespace(validator_type="quality", validator_id="quality", tooling={
        "test_command": "false",
    })]

    def refuse(*args, **kwargs):
        matching = [
            event for event in audit_log.get_history("verification_executed")
            if event.data.get("commit") == integration_commit
        ]
        assert matching and matching[-1].data["outcome"] != "pass"
        audit_log.append_event("unverified_merge_blocked", {
            "op": "unverified_merge_blocked", "task_ref": "failed_plan",
            "branch": "plan/failed/integration", "target_commit": integration_commit,
            "reason": "No passing verification event", "session_id": None,
        })
        return 1, True, None

    with patch("snodo.infrastructure.worktree.worktree_dir", return_value=plan_project_env), \
         patch("snodo.cli.commands.run_merge._merge_on_success", side_effect=refuse) as delivery_gate:
        assert _deliver_plan_integration(
            str(plan_project_env), "plan/failed/integration", "failed_plan", "combine tasks",
            protocol, "producer", audit_log,
        ) == 2
    delivery_gate.assert_called_once()
    assert audit_log.get_history("unverified_merge_blocked")


def test_queue_merge_head_requires_passing_verification(tmp_path, monkeypatch):
    from git import Repo
    from snodo.cli.commands.plan_run import _verify_queue_merge_head
    from snodo.infrastructure.audit import AuditLog

    repo = Repo.init(tmp_path)
    repo.config_writer().set_value("user", "name", "Test").release()
    repo.config_writer().set_value("user", "email", "test@example.com").release()
    (tmp_path / "test.txt").write_text("content\n")
    repo.index.add(["test.txt"])
    commit = repo.index.commit("queue head").hexsha
    repo.close()
    audit = AuditLog(str(tmp_path / ".snodo" / "audit.log"))
    protocol = SimpleNamespace(validators=[SimpleNamespace(validator_type="quality")])

    class FailingValidator:
        def __init__(self, *_args, **_kwargs):
            pass

        def evaluate(self, context):
            context.audit_log.append_event("verification_executed", {
                "op": "verification_executed", "task_ref": context.task_id,
                "validator_id": "quality", "commit": commit,
                "returncode": 1, "outcome": "fail", "command": "pytest",
            })

    monkeypatch.setattr("snodo.validators.quality.QualityValidator", FailingValidator)
    assert not _verify_queue_merge_head(
        str(tmp_path), tmp_path, "queue:default", protocol, audit, "HEAD"
    )
    assert audit.get_history("unverified_merge_blocked")


@pytest.mark.parametrize("delivery", ["local_merge", "push_branch", "change_request"])
def test_plan_integration_delivery_uses_real_git_and_delivery_gate(tmp_path, delivery):
    """Exercise the plan delivery boundary against real local Git repositories."""
    from git import Repo

    from snodo.infrastructure.audit import AuditLog

    root = tmp_path / "project"
    root.mkdir()
    remote_path = tmp_path / "remote.git"
    remote = Repo.init(remote_path, bare=True)
    root_repo = Repo.init(root)
    root_repo.config_writer().set_value("user", "name", "Test").release()
    root_repo.config_writer().set_value("user", "email", "test@example.com").release()
    (root / "base.txt").write_text("base\n")
    root_repo.index.add(["base.txt"])
    base = root_repo.index.commit("base")
    root_repo.create_remote("origin", str(remote_path))
    root_repo.git.push("-u", "origin", "HEAD:main")
    integration = tmp_path / "integration"
    branch = "plan/demo/integration"
    root_repo.git.worktree("add", "-b", branch, str(integration), base.hexsha)
    integration_repo = Repo(integration)
    for name in ("one", "two"):
        (integration / f"{name}.txt").write_text(f"{name}\n")
        integration_repo.index.add([f"{name}.txt"])
        integration_repo.index.commit(f"task {name}")
    combined = integration_repo.head.commit.hexsha
    integration_repo.close()
    root_repo.close()
    remote.close()

    audit = AuditLog(str(tmp_path / "audit.log"))
    audit.append_event("verification_executed", {
        "op": "verification_executed", "task_ref": "demo",
        "validator_id": "quality", "returncode": 0, "commit": combined,
        "outcome": "pass", "command": "true",
    })
    provider_calls = []

    class Provider:
        def create_change_request(self, source, title, body, target_branch=None):
            provider_calls.append((source, title, body, target_branch))
            return "cr-1"

    protocol = MagicMock()
    protocol.delivery_for.return_value = delivery
    protocol.execution.delivery_remote = "origin"
    protocol.metadata = {"provider": "stub"}
    protocol.validators = []
    with patch("snodo.providers.registry.detect_provider", return_value=Provider()):
        result = _deliver_plan_integration(
            str(root), branch, "demo", "two-task plan", protocol, "producer", audit,
            integration_path=integration,
        )
    assert result == 0
    with Repo(str(root)) as repo:
        if delivery == "local_merge":
            assert (root / "one.txt").read_text() == "one\n"
            assert (root / "two.txt").read_text() == "two\n"
            assert branch not in repo.heads
        else:
            refs = repo.git.ls_remote("origin", branch)
            assert combined in refs
    assert len(provider_calls) == (1 if delivery == "change_request" else 0)


def test_plan_invalid_wave_filter_fails(plan_project_env, capsys):
    """Passing a non-existent wave ID (--wave 99) fails with exit code 1."""
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "invalid_wave_plan")

    args = SimpleNamespace(
        protocol=".snodo/protocol.yml",
        model=None,
        plan=plan_name,
        wave="99",
        mock=True,
        interactive=False,
        no_isolation=True,
    )

    result = _run_plan(args)
    assert result == 1
    err = capsys.readouterr().err
    assert "Wave 99 not found in plan" in err


def test_plan_missing_spec_file_fails(plan_project_env, capsys):
    """Failure mode: task listed in plan but missing spec file on disk sets task to blocked and halts."""
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "missing_spec_plan")

    # Remove the spec file for task_1_1
    spec_file = planner.plans_dir / plan_name / "wave_1" / "task_1_1_task.md"
    spec_file.unlink()

    args = SimpleNamespace(
        protocol=".snodo/protocol.yml",
        model=None,
        plan=plan_name,
        wave=None,
        mock=True,
        interactive=False,
        no_isolation=True,
    )

    result = _run_plan(args)
    assert result == 1

    err = capsys.readouterr().err
    assert "Plan violates well-formedness conditions" in err
    assert "Missing spec: task_1_1" in err


def test_wave_validation_block_shows_validator_reason(plan_project_env, capsys):
    from snodo.core.interfaces import ValidatorResult

    protocol_path = plan_project_env / ".snodo" / "protocol.yml"
    protocol_path.write_text(protocol_path.read_text().replace(
        'validators: ["quality"]', 'validators: ["quality", "architecture"]',
    ).replace(
        'disagreement_policy: "unanimous"',
        '  - validator_id: "architecture"\n'
        '    validator_type: "quality"\n'
        '    scope: "wave"\n'
        '    evaluation_phase: "pre_execute"\n'
        '    criteria: ["Check architecture"]\n'
        'disagreement_policy: "unanimous"',
    ))
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "wave_validator_block_plan")
    args = SimpleNamespace(
        protocol=".snodo/protocol.yml", model=None, plan=plan_name, wave="1",
        mock=True, interactive=False, no_isolation=True,
    )

    with patch(
        "snodo.engine.validators.ValidatorRunner.run",
        return_value=[ValidatorResult(
            validator_id="architecture", severity="blocker",
            justification="The module boundaries are not specified.",
        )],
    ):
        assert _run_plan(args) == 1

    err = capsys.readouterr().err
    assert "Wave 1: blocked by wave-scoped validation:" in err
    assert "architecture: The module boundaries are not specified." in err



def test_wave_validation_pass_does_not_show_block_reason(plan_project_env, capsys):
    from snodo.core.interfaces import ValidatorResult

    protocol_path = plan_project_env / ".snodo" / "protocol.yml"
    protocol_path.write_text(protocol_path.read_text().replace(
        'validators: ["quality"]', 'validators: ["quality", "architecture"]',
    ).replace(
        'disagreement_policy: "unanimous"',
        '  - validator_id: "architecture"\n'
        '    validator_type: "quality"\n'
        '    scope: "wave"\n'
        '    evaluation_phase: "pre_execute"\n'
        '    criteria: ["Check architecture"]\n'
        'disagreement_policy: "unanimous"',
    ))
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "wave_validator_pass_plan")
    args = SimpleNamespace(
        protocol=".snodo/protocol.yml", model=None, plan=plan_name, wave="1",
        mock=True, interactive=False, no_isolation=True,
    )

    with patch(
        "snodo.engine.validators.ValidatorRunner.run",
        return_value=[ValidatorResult(
            validator_id="architecture", severity="pass",
            justification="Architecture is sufficiently specified.",
        )],
    ):
        assert _run_plan(args) == 0

    output = capsys.readouterr()
    assert "architecture: Architecture is sufficiently specified." not in output.out
    assert "architecture: Architecture is sufficiently specified." not in output.err


def test_plan_dependency_blocking_fails(plan_project_env, capsys):
    """Failure mode: wave 2 blocked because wave 1 is incomplete/failed returns exit code 1."""
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "blocked_dep_plan")

    # Mark task_1_1 as blocked
    planner.update_status(plan_name, "task_1_1", "blocked")

    args = SimpleNamespace(
        protocol=".snodo/protocol.yml",
        model=None,
        plan=plan_name,
        wave="2",  # Try to execute wave 2 directly
        mock=True,
        interactive=False,
        no_isolation=True,
    )

    result = _run_plan(args)
    assert result == 1

    out = capsys.readouterr().out
    assert "Wave 2: blocked (depends on: 1)" in out


def test_plan_dependency_not_finished_names_that(plan_project_env, capsys):
    """A dependency wave whose task has not run yet is reported as not finished,
    not as unmerged — the operator should look at the task, not at a merge."""
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "not_finished_dep_plan")

    # task_1_1 is left at its default "pending" status: never attempted.

    args = SimpleNamespace(
        protocol=".snodo/protocol.yml",
        model=None,
        plan=plan_name,
        wave="2",
        mock=True,
        interactive=False,
        no_isolation=True,
    )

    result = _run_plan(args)
    assert result == 1

    out = capsys.readouterr().out
    assert "Wave 2: blocked (depends on: 1)" in out
    assert "unmerged" not in out
    assert "merge" not in out


def test_plan_dependency_unmerged_names_that(plan_project_env, capsys):
    """A dependency wave whose task finished (gate-verified) but sits unmerged
    must be reported as unmerged, naming the task waiting to merge — not as
    an incomplete dependency (distinguish-unmerged-from-incomplete)."""
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "unmerged_dep_plan")

    planner.update_status(plan_name, "task_1_1", "unmerged")

    args = SimpleNamespace(
        protocol=".snodo/protocol.yml",
        model=None,
        plan=plan_name,
        wave="2",
        mock=True,
        interactive=False,
        no_isolation=True,
    )

    result = _run_plan(args)
    assert result == 1

    out = capsys.readouterr().out
    assert "Wave 2: blocked (depends on: 1 (finished, waiting to merge: task_1_1))" in out


def test_plan_task_execution_failure(plan_project_env, capsys):
    """Failure mode: when _execute_task fails (returns 1), task is marked blocked and plan halts."""
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "exec_fail_plan")

    args = SimpleNamespace(
        protocol=".snodo/protocol.yml",
        model=None,
        plan=plan_name,
        wave=None,
        mock=True,
        interactive=False,
        no_isolation=True,
    )

    # Patch _execute_task to simulate execution failure (returns 1)
    with patch("snodo.cli.commands.run_cmd._execute_task", return_value=1):
        result = _run_plan(args)

    assert result == 1
    err = capsys.readouterr().err
    assert "[task_1_1] FAILED" in err

    status = planner.get_status(plan_name)
    assert status["tasks"]["task_1_1"]["status"] == "blocked"
    # Task 2.1 in wave 2 should not have been executed
    assert status["tasks"]["task_2_1"]["status"] == "pending"


def test_plan_interactive_user_skip(plan_project_env, capsys):
    """Interactive mode: user declining task execution skips the task."""
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "interactive_plan")

    args = SimpleNamespace(
        protocol=".snodo/protocol.yml",
        model=None,
        plan=plan_name,
        wave="1",
        mock=True,
        interactive=True,
        no_isolation=True,
    )

    # User answers 'n' when prompted
    with patch("builtins.input", return_value="n"):
        result = _run_plan(args)

    assert result == 0
    out = capsys.readouterr().out
    assert "[task_1_1] skipped (user)" in out

    status = planner.get_status(plan_name)
    # Task remains pending
    assert status["tasks"]["task_1_1"]["status"] == "pending"


def test_plan_cli_main_integration(plan_project_env):
    """CLI main() integration: snodo run --plan <plan> --mock executes via CLI entrypoint."""
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "cli_plan")

    with patch("sys.argv", ["snodo", "run", "--plan", plan_name, "--mock", "--no-isolation"]):
        result = main()

    assert result == 0
    status = planner.get_status(plan_name)
    assert status["tasks"]["task_1_1"]["status"] == "completed"


@pytest.mark.parametrize(
    ("trigger", "queue", "job_id"),
    [("cli", None, None), ("cli", None, "j_cli001"), ("queue", "nightly", "j_queue1")],
)
def test_plan_run_history_shape_for_cli_triggers(plan_project_env, trigger, queue, job_id, monkeypatch):
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, f"history_{trigger}")
    if job_id:
        monkeypatch.setenv("SNODO_JOB_ID", job_id)
    else:
        monkeypatch.delenv("SNODO_JOB_ID", raising=False)
    args = _make_plan_args(plan_name, trigger=trigger, queue=queue)
    from snodo.infrastructure.audit import AuditLog
    audit_log = AuditLog(str(plan_project_env / ".snodo" / "audit.log"))
    args.audit_log = audit_log
    with patch("snodo.cli.commands.run_cmd._execute_task", return_value=0):
        assert _run_plan(args) == 0

    events = audit_log.get_history()
    proposal = next(event for event in events if event.event_type == "plan_proposed")
    run = next(event for event in events if event.event_type == "plan_run")
    expected_waves = [
        {"wave_id": 1, "task_refs": ["task_1_1"]},
        {"wave_id": 2, "task_refs": ["task_2_1"]},
    ]
    assert {key: proposal.data[key] for key in ("plan_name", "waves")} == {
        "plan_name": plan_name, "waves": expected_waves,
    }
    assert proposal.data["intent"] == "Build feature plan"
    assert run.data["plan_name"] == plan_name
    assert run.data["intent"] == "Build feature plan"
    assert run.data["waves"] == expected_waves
    assert run.data["trigger"] == trigger
    assert run.data.get("queue") == queue
    assert run.data["job_id"] == job_id
    assert run.data["mode"] == "producer"


def test_plan_run_history_bounds_intent_with_recon_marker(plan_project_env, monkeypatch):
    import yaml
    from snodo.infrastructure.audit import AuditLog
    from snodo.mcp.planner import _PLAN_INTENT_LIMIT, _PLAN_INTENT_MARKER

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "long_intent")
    plan_file = plan_project_env / ".snodo" / "plans" / plan_name / "plan.yml"
    data = yaml.safe_load(plan_file.read_text())
    data["intent"] = "x" * (_PLAN_INTENT_LIMIT + 100)
    plan_file.write_text(yaml.safe_dump(data))
    audit_log = AuditLog(str(plan_project_env / ".snodo" / "audit.log"))
    args = _make_plan_args(plan_name, trigger="cli")
    args.audit_log = audit_log
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)
    with patch("snodo.cli.commands.run_cmd._execute_task", return_value=0):
        assert _run_plan(args) == 0

    events = audit_log.get_history()
    for event_type in ("plan_proposed", "plan_run"):
        event = next(event for event in events if event.event_type == event_type)
        assert len(event.data["intent"]) == _PLAN_INTENT_LIMIT
        assert event.data["intent"].endswith(_PLAN_INTENT_MARKER)


# ---------------------------------------------------------------------------
# Blocked-task resume through the retry path (Fixes #131)
# ---------------------------------------------------------------------------

def _make_plan_args(plan_name, **overrides):
    """Build the SimpleNamespace args used by _run_plan / _execute_wave_task."""
    args = SimpleNamespace(
        protocol=".snodo/protocol.yml",
        model=None,
        plan=plan_name,
        wave=None,
        mock=True,
        interactive=False,
        no_isolation=True,
    )
    for k, v in overrides.items():
        setattr(args, k, v)
    return args


def _setup_session_with_failure(project_dir, task_id, attempt=1, spec="Spec for task 1.1"):
    """Create an active session carrying task_failure context for *task_id*.

    Returns the SessionManager so tests can attach it to args.session_manager.
    """
    from snodo.infrastructure.session import SessionManager
    from snodo.infrastructure.state import ProjectState, write_state
    from snodo.protocols import _TEMPLATE_PROTOCOLS

    protocol = _TEMPLATE_PROTOCOLS["solo"]
    mode = protocol.modes[0].mode_id
    write_state(project_dir, ProjectState(current_mode=mode))

    session_mgr = SessionManager(sessions_dir=project_dir / ".snodo" / "sessions")
    session = session_mgr.create_session(mode, str(project_dir))
    session_mgr.update_decision(session.session_id, "task_failure", {
        task_id: {
            "spec": spec,
            "branch": f"task/{task_id}",
            "attempt": attempt,
            "failed_validators": [
                {
                    "validator_id": "quality",
                    "severity": "blocker",
                    "justification": "tests do not pass",
                }
            ],
            "files_changed": ["src/a.py"],
        },
    })
    return session_mgr


def test_blocked_task_with_failure_context_resumes_as_retry(plan_project_env, capsys):
    """A blocked task with failure context resumes through the retry path."""
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "retry_plan")
    planner.update_status(plan_name, "task_1_1", "blocked")

    session_mgr = _setup_session_with_failure(plan_project_env, "task_1_1")
    args = _make_plan_args(plan_name, session_manager=session_mgr)

    executed = []

    def mock_retry_task(a, task_id, project_root, session_manager):
        executed.append(task_id)
        return 0

    with patch("snodo.cli.commands.run_cmd._retry_task", side_effect=mock_retry_task):
        result = _run_plan(args)

    assert result == 0
    assert executed == ["task_1_1"]
    out = capsys.readouterr().out
    assert "[task_1_1] resuming as retry (failure context found)" in out


def test_blocked_task_resumes_as_retry_with_frozen_run_args(plan_project_env):
    """The real RunArgs object is frozen; resuming a blocked task must not assign to it."""
    from snodo.cli.commands.run_cmd import RunArgs

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "retry_frozen_plan")
    planner.update_status(plan_name, "task_1_1", "blocked")

    session_mgr = _setup_session_with_failure(plan_project_env, "task_1_1")
    args = RunArgs(
        plan=plan_name, mock=True, no_isolation=True, session_manager=session_mgr,
    )

    executed = []

    def mock_retry_task(a, task_id, project_root, session_manager):
        executed.append(task_id)
        return 0

    with patch("snodo.cli.commands.run_cmd._retry_task", side_effect=mock_retry_task):
        result = _run_plan(args)

    assert result == 0
    assert executed == ["task_1_1"]
    status = planner.get_status(plan_name)
    assert status["tasks"]["task_1_1"]["status"] == "completed"
    assert status["tasks"]["task_2_1"]["status"] == "completed"


@pytest.mark.parametrize("replacement,hand_edit,expected", [(True, False, True), (False, True, False), (False, False, False)])
def test_pending_task_fresh_start_only_after_supported_spec_replacement(
    plan_project_env, replacement, hand_edit, expected
):
    """Pending wave dispatch recognizes only an authored replacement."""
    from snodo.cli.commands.plan_retry import spec_hash_of

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "pending_replacement")
    task_id = "task_1_1"
    original = "Spec for task 1.1"
    session_mgr = _setup_session_with_failure(plan_project_env, task_id, spec=original)
    spec_path = planner.plans_dir / plan_name / "wave_1" / f"{task_id}_task.md"
    changed = "replacement spec"
    if replacement or hand_edit:
        spec_path.write_text(changed)
    if replacement:
        status_path = planner.plans_dir / plan_name / "status.json"
        data = planner.get_status(plan_name)
        data["tasks"][task_id]["spec_hash"] = spec_hash_of(changed)
        status_path.write_text(__import__("json").dumps(data))
    planner.update_status(plan_name, task_id, "pending")
    args = _make_plan_args(plan_name, session_manager=session_mgr)
    seen = []

    def execute(a, protocol, task, model):
        if task.id == task_id:
            seen.append(bool(getattr(a, "fresh_start", False)))
        return 0

    with patch("snodo.cli.commands.run_cmd._execute_task", side_effect=execute):
        assert _run_plan(args) == 0
    assert seen == [expected]


def test_blocked_task_without_context_runs_fresh(plan_project_env, capsys):
    """A blocked task with no failure context runs fresh and says so."""
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "fresh_plan")
    planner.update_status(plan_name, "task_1_1", "blocked")

    args = _make_plan_args(plan_name, session_manager=MagicMock())

    executed = []

    def mock_execute_task(a, protocol, task, model):
        executed.append(task.id)
        return 0

    with patch("snodo.cli.commands.run_cmd._execute_task", side_effect=mock_execute_task):
        result = _run_plan(args)

    assert result == 0
    assert executed == ["task_1_1", "task_2_1"]
    out = capsys.readouterr().out
    assert "[task_1_1] no failure context found; running fresh" in out
    assert "[task_1_1] executing..." in out
    status = planner.get_status(plan_name)
    assert status["tasks"]["task_1_1"]["status"] == "completed"


def test_blocked_task_at_max_retries_not_reexecuted(plan_project_env, capsys):
    """A task at max_retries is not re-executed and prints abandon/override guidance."""
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "exhausted_plan")
    planner.update_status(plan_name, "task_1_1", "blocked")

    session_mgr = _setup_session_with_failure(plan_project_env, "task_1_1", attempt=3)
    args = _make_plan_args(plan_name, session_manager=session_mgr)

    executed = []

    def mock_execute_task(a, protocol, task, model):
        executed.append(task.id)
        return 0

    with patch("snodo.cli.commands.run_cmd._execute_task", side_effect=mock_execute_task):
        result = _run_plan(args)

    assert result == 1
    assert executed == []
    out = capsys.readouterr().out
    assert "[task_1_1] not re-executed (max_retries reached)" in out
    assert "Task task_1_1 has failed 3 times." in out
    assert "snodo run --retry task_1_1" in out
    # The guidance must never print a retry that rewrites the task it is
    # suggesting: the placeholder spec used to be pasted as the new spec.
    assert '"revised spec"' not in out
    assert 'snodo run --retry task_1_1 "' not in out
    assert "snodo task abandon task_1_1" in out
    status = planner.get_status(plan_name)
    assert status["tasks"]["task_1_1"]["status"] == "blocked"


@pytest.mark.parametrize(
    ("retry_exit", "expected_status"),
    [(0, "completed"), (1, "blocked")],
    ids=["retry-completed", "retry-blocked"],
)
def test_blocked_task_retry_is_in_progress_while_running(
    plan_project_env, retry_exit, expected_status
):
    """A retried blocked task is marked in_progress before it runs."""
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, f"retry_status_{expected_status}")
    planner.update_status(plan_name, "task_1_1", "blocked")

    session_mgr = _setup_session_with_failure(plan_project_env, "task_1_1")
    args = _make_plan_args(plan_name, session_manager=session_mgr)
    seen_during_retry = []

    def mock_retry_task(a, task_id, project_root, session_manager):
        seen_during_retry.append(
            planner.get_status(plan_name)["tasks"][task_id]["status"]
        )
        return retry_exit

    with patch("snodo.cli.commands.run_cmd._retry_task", side_effect=mock_retry_task):
        with patch("snodo.cli.commands.run_cmd._execute_task", return_value=0):
            result = _run_plan(args)

    assert result == (0 if retry_exit == 0 else 1)
    assert seen_during_retry == ["in_progress"]
    assert planner.get_status(plan_name)["tasks"]["task_1_1"]["status"] == expected_status


@pytest.mark.parametrize(
    "error",
    [RuntimeError("retry failed"), KeyboardInterrupt()],
    ids=["exception", "ctrl-c"],
)
def test_blocked_task_retry_interruption_matches_fresh_status(plan_project_env, error):
    """A retried task that raises or is interrupted keeps the fresh-task status."""
    from snodo.cli.commands.plan_run import _execute_wave_task

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "retry_interrupted")
    planner.update_status(plan_name, "task_1_1", "blocked")

    session_mgr = _setup_session_with_failure(plan_project_env, "task_1_1")
    args = _make_plan_args(plan_name, session_manager=session_mgr)
    protocol = SimpleNamespace(initial_mode="producer", execution=SimpleNamespace(max_retries=3))
    seen_during_retry = []

    def mock_retry_task(a, task_id, project_root, session_manager):
        seen_during_retry.append(
            planner.get_status(plan_name)["tasks"][task_id]["status"]
        )
        raise error

    with patch("snodo.cli.commands.run_cmd._retry_task", side_effect=mock_retry_task):
        with pytest.raises(type(error)):
            _execute_wave_task(planner, args, protocol, None, "1", "task_1_1")

    assert seen_during_retry == ["in_progress"]
    # A fresh task keeps the in_progress write when execution raises or is
    # interrupted; the retry path leaves the same status.
    assert planner.get_status(plan_name)["tasks"]["task_1_1"]["status"] == "in_progress"


def test_blocked_task_at_retry_limit_keeps_status_unchanged(plan_project_env):
    """Reaching max_retries leaves the blocked status untouched."""
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "retry_limit_unchanged")
    planner.update_status(plan_name, "task_1_1", "blocked")

    session_mgr = _setup_session_with_failure(plan_project_env, "task_1_1", attempt=3)
    args = _make_plan_args(plan_name, session_manager=session_mgr)
    retried = []

    def mock_retry_task(a, task_id, project_root, session_manager):
        retried.append(task_id)
        return 0

    with patch("snodo.cli.commands.run_cmd._retry_task", side_effect=mock_retry_task):
        with patch("snodo.cli.commands.run_cmd._execute_task", return_value=0):
            result = _run_plan(args)

    assert result == 1
    assert retried == []
    assert planner.get_status(plan_name)["tasks"]["task_1_1"]["status"] == "blocked"


def test_finished_queue_plan_suppresses_header_but_direct_run_keeps_it(
    plan_project_env, capsys
):
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "finished_queue_plan")
    planner.update_status(plan_name, "task_1_1", "completed")
    planner.update_status(plan_name, "task_2_1", "completed")

    assert _run_plan(_make_plan_args(plan_name, trigger="queue")) == 0
    queue_output = capsys.readouterr().out
    assert f"Plan: {plan_name}" not in queue_output
    assert "Intent: Build feature plan" not in queue_output

    assert _run_plan(_make_plan_args(plan_name, trigger="cli")) == 0
    direct_output = capsys.readouterr().out
    assert f"Plan: {plan_name}" in direct_output
    assert "Intent: Build feature plan" in direct_output


def test_completed_task_still_skipped(plan_project_env, capsys):
    """A completed task is still skipped on re-run."""
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "skip_plan")
    planner.update_status(plan_name, "task_1_1", "completed")

    args = _make_plan_args(plan_name)

    executed = []

    def mock_execute_task(a, protocol, task, model):
        executed.append(task.id)
        return 0

    with patch("snodo.cli.commands.run_cmd._execute_task", side_effect=mock_execute_task):
        result = _run_plan(args)

    assert result == 0
    assert executed == ["task_2_1"]
    out = capsys.readouterr().out
    assert "[task_1_1] skipped (completed)" in out
    status = planner.get_status(plan_name)
    assert status["tasks"]["task_1_1"]["status"] == "completed"
    assert status["tasks"]["task_2_1"]["status"] == "completed"


# ---------------------------------------------------------------------------
# The plan layer reports the outcome the engine decided (Fixes #231)
# ---------------------------------------------------------------------------

def _setup_session_with_halt(project_dir, task_id, final_decision, status="blocked",
                             spec="Spec for task 1.1"):
    """Create an active session whose checkpoint carries a halt record for *task_id*.

    Mirrors what ``WritebackMixin._auto_write_halt_payload`` persists. Returns
    the SessionManager so tests can attach it to args.session_manager.
    """
    from snodo.infrastructure.session import SessionManager
    from snodo.infrastructure.state import ProjectState, write_state
    from snodo.protocols import _TEMPLATE_PROTOCOLS

    protocol = _TEMPLATE_PROTOCOLS["solo"]
    mode = protocol.modes[0].mode_id
    write_state(project_dir, ProjectState(current_mode=mode))

    session_mgr = SessionManager(sessions_dir=project_dir / ".snodo" / "sessions")
    session = session_mgr.create_session(mode, str(project_dir))
    session_mgr.update_decision(session.session_id, "halt", {
        task_id: {
            "status": status,
            "halt_type": final_decision,
            "final_decision": final_decision,
            "raw_halt_type": final_decision,
            "reason": "halt recorded",
            "task_id": task_id,
            "task_spec": spec,
            "phase": "pre_execute",
            "validator_results": [],
        },
    })
    return session_mgr


def _run_plan_with_halt(plan_project_env, plan_name, final_decision):
    """Execute a plan whose task_1_1 halts with the given engine outcome.

    Seeds the active session's halt record before the run and patches
    ``_execute_task`` to fail (exit 1) on the first task only. Returns the
    plan runner result and the capsys output.
    """
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, plan_name)
    session_mgr = _setup_session_with_halt(plan_project_env, "task_1_1", final_decision)
    args = _make_plan_args(plan_name, session_manager=session_mgr)

    def mock_execute_task(a, protocol, task, model):
        return 1 if task.id == "task_1_1" else 0

    with patch("snodo.cli.commands.run_cmd._execute_task", side_effect=mock_execute_task):
        result = _run_plan(args)
    return planner, result


@pytest.mark.parametrize(
    ("final_decision", "report_line", "plan_status"),
    [
        ("blocker", "[task_1_1] BLOCKED", "blocked"),
        ("escalate", "[task_1_1] ESCALATED", "blocked"),
        ("validator_error", "[task_1_1] VALIDATOR ERROR", "errored"),
        ("internal_error", "[task_1_1] INTERNAL ERROR", "errored"),
        ("environment_error", "[task_1_1] ENVIRONMENT ERROR", "errored"),
    ],
    ids=["blocker", "escalate", "validator_error", "internal_error", "environment_error"],
)
def test_plan_report_names_each_engine_outcome(
    plan_project_env, capsys, final_decision, report_line, plan_status
):
    """The plan report names the engine outcome instead of collapsing to FAILED."""
    planner, result = _run_plan_with_halt(plan_project_env, "outcome_plan", final_decision)

    assert result == 1
    err = capsys.readouterr().err
    assert report_line in err, err

    status = planner.get_status("outcome_plan")
    assert status["tasks"]["task_1_1"]["status"] == plan_status
    # Wave 2 depends on wave 1, so it is not reached.
    assert status["tasks"]["task_2_1"]["status"] == "pending"


def test_validator_error_is_not_sent_to_retry_path(plan_project_env, capsys):
    """A validator_error is recorded errored and re-runs fresh with no failure context.

    The halted task does not feed its reason to the next attempt as a critique:
    a fresh plan run re-executes it in the fresh path (no failure context is
    consumed), so the next coder gets no ``Previous attempt failed`` prompt.
    """
    from snodo.infrastructure.state import read_state

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "valerr_plan")
    session_mgr = _setup_session_with_halt(plan_project_env, "task_1_1", "validator_error")
    args = _make_plan_args(plan_name, session_manager=session_mgr)

    def mock_execute_task(a, protocol, task, model):
        assert "Previous attempt" not in task.spec
        assert "failed pre-validation" not in task.spec
        return 1 if task.id == "task_1_1" else 0

    with patch("snodo.cli.commands.run_cmd._execute_task", side_effect=mock_execute_task):
        result = _run_plan(args)

    assert result == 1
    err = capsys.readouterr().err
    assert "[task_1_1] VALIDATOR ERROR" in err
    status = planner.get_status(plan_name)
    assert status["tasks"]["task_1_1"]["status"] == "errored", status
    assert status["tasks"]["task_2_1"]["status"] == "pending"

    # The halt record produced NO task_failure context (never fed forward), and
    # the session checkpoint's active task_failure store carries nothing for it.
    state = read_state(plan_project_env)
    session = session_mgr.get_active_session(state.current_mode, str(plan_project_env))
    failures = session.checkpoint.decisions.get("task_failure", {})
    assert task_failure_for(failures, "task_1_1") is None

    # A second plan run treats the errored task as fresh work, not a retry,
    # and hands the next coder a clean spec.
    executed_specs = []

    def mock_execute_task_2(a, protocol, task, model):
        executed_specs.append((task.id, task.spec))
        return 0

    with patch("snodo.cli.commands.run_cmd._execute_task", side_effect=mock_execute_task_2):
        result = _run_plan(args)
    assert result == 0
    first_task_specs = [spec for tid, spec in executed_specs if tid == "task_1_1"]
    assert first_task_specs == ["Spec for task 1.1"], executed_specs


def test_environment_error_is_not_sent_to_retry_path(plan_project_env, capsys):
    """An environment fault records errored, not blocked, and spawns no recovery.

    The motivating case: the coder's binary is not installed where the run
    executes while the spec passed every validator. The task must not read as
    blocked on its content, no task_failure context may exist for it, and a
    second plan run must re-execute the UNCHANGED spec fresh — not hand a
    coder a critique of work that was never written.
    """
    from snodo.infrastructure.state import read_state

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "envfail_plan")
    session_mgr = _setup_session_with_halt(
        plan_project_env, "task_1_1", "environment_error",
    )
    args = _make_plan_args(plan_name, session_manager=session_mgr)

    def mock_execute_task(a, protocol, task, model):
        assert "Previous attempt" not in task.spec
        return 1 if task.id == "task_1_1" else 0

    with patch("snodo.cli.commands.run_cmd._execute_task", side_effect=mock_execute_task):
        result = _run_plan(args)

    assert result == 1
    err = capsys.readouterr().err
    assert "[task_1_1] ENVIRONMENT ERROR" in err
    status = planner.get_status(plan_name)
    assert status["tasks"]["task_1_1"]["status"] == "errored", status

    state = read_state(plan_project_env)
    session = session_mgr.get_active_session(state.current_mode, str(plan_project_env))
    failures = session.checkpoint.decisions.get("task_failure", {})
    assert task_failure_for(failures, "task_1_1") is None

    executed_specs = []

    def mock_execute_task_2(a, protocol, task, model):
        executed_specs.append((task.id, task.spec))
        return 0

    with patch("snodo.cli.commands.run_cmd._execute_task", side_effect=mock_execute_task_2):
        result = _run_plan(args)
    assert result == 0
    first_task_specs = [spec for tid, spec in executed_specs if tid == "task_1_1"]
    assert first_task_specs == ["Spec for task 1.1"], executed_specs


def task_failure_for(failures, task_id):
    """Return the task_failure entry for *task_id* when present, else None."""
    if not isinstance(failures, dict):
        return None
    entry = failures.get(task_id)
    return entry if isinstance(entry, dict) else None


def test_halt_outcome_resolves_from_job_state_before_session(plan_project_env, capsys):
    """The outcome resolves from the engine's own job state.json, not the fallback."""
    import json

    from snodo.infrastructure.state import ProjectState, write_state
    from snodo.protocols import _TEMPLATE_PROTOCOLS
    from snodo.cli.commands.plan_run import _halt_outcome

    protocol = _TEMPLATE_PROTOCOLS["solo"]
    mode = protocol.modes[0].mode_id
    write_state(plan_project_env, ProjectState(current_mode=mode))

    from snodo.infrastructure.session import SessionManager
    session_mgr = SessionManager(sessions_dir=plan_project_env / ".snodo" / "sessions")
    session = session_mgr.create_session(mode, str(plan_project_env))

    # A job record and a different session record: the job wins.
    job_dir = plan_project_env / ".snodo" / "jobs" / "j_test"
    job_dir.mkdir(parents=True)
    (job_dir / "state.json").write_text(json.dumps({
        "halt": {
            "task_id": "task_1_1",
            "status": "blocked",
            "halt_type": "blocker",
            "final_decision": "blocker",
            "raw_halt_type": "blocker",
        }
    }))
    session_mgr.update_decision(session.session_id, "halt", {
        "task_1_1": {
            "task_id": "task_1_1",
            "halt_type": "validator_error",
            "final_decision": "validator_error",
        }
    })

    assert _halt_outcome(session, "task_1_1") == "blocker"


def _write_halt_job(project_dir, job_id, task_id, outcome, mtime=None):
    """Create a job state.json carrying a halt for *task_id*."""
    import json
    import os

    job_dir = project_dir / ".snodo" / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    state_path = job_dir / "state.json"
    state_path.write_text(json.dumps({
        "halt": {
            "task_id": task_id,
            "status": "blocked",
            "halt_type": outcome,
            "final_decision": outcome,
            "raw_halt_type": outcome,
        }
    }))
    if mtime is not None:
        os.utime(state_path, (mtime, mtime))
    return state_path


def test_halt_outcome_uses_most_recent_job_for_task(plan_project_env):
    """When retries recorded a halt, the newest job decides the outcome."""
    from snodo.cli.commands.plan_run import _halt_outcome_from_task_state

    session = SimpleNamespace(project_root=plan_project_env)
    _write_halt_job(plan_project_env, "j_0001", "task_1_1", "blocker", mtime=1000)
    _write_halt_job(plan_project_env, "j_ffff", "task_1_1", "validator_error", mtime=2000)

    assert _halt_outcome_from_task_state(session, "task_1_1") == "validator_error"


def test_halt_outcome_checks_known_job_before_newer_jobs(plan_project_env):
    """The runner's known job id is checked first even if another job is newer."""
    from snodo.cli.commands.plan_run import _halt_outcome

    session = SimpleNamespace(project_root=plan_project_env)
    _write_halt_job(plan_project_env, "j_known", "task_1_1", "escalate", mtime=1000)
    _write_halt_job(plan_project_env, "j_newer", "task_1_1", "internal_error", mtime=2000)

    assert _halt_outcome(session, "task_1_1", job_id="j_known") == "escalate"


def test_halt_outcome_stops_parsing_after_first_match(plan_project_env, monkeypatch):
    """Older job state files are not parsed once the newest match is found."""
    import json

    from snodo.cli.commands.plan_run import _halt_outcome_from_task_state

    session = SimpleNamespace(project_root=plan_project_env)
    _write_halt_job(plan_project_env, "j_old", "task_1_1", "blocker", mtime=1000)
    _write_halt_job(plan_project_env, "j_new", "task_1_1", "environment_error", mtime=2000)
    calls = []
    real_loads = json.loads

    def counting_loads(value):
        calls.append(value)
        return real_loads(value)

    monkeypatch.setattr("snodo.cli.commands.plan_run.json.loads", counting_loads)

    assert _halt_outcome_from_task_state(session, "task_1_1") == "environment_error"
    assert len(calls) == 1


def test_halt_outcome_skips_unreadable_and_malformed_job_states(plan_project_env, monkeypatch):
    """Unreadable, non-dict and partial state files are skipped."""
    import json

    from snodo.cli.commands.plan_run import _halt_outcome_from_task_state

    session = SimpleNamespace(project_root=plan_project_env)
    _write_halt_job(plan_project_env, "j_valid", "task_1_1", "blocker", mtime=1000)
    bad_path = plan_project_env / ".snodo" / "jobs" / "j_unreadable" / "state.json"
    bad_path.parent.mkdir(parents=True)
    bad_path.write_text("{}")
    bad_path.touch()
    import os
    os.utime(bad_path, (2000, 2000))
    malformed_path = plan_project_env / ".snodo" / "jobs" / "j_malformed" / "state.json"
    malformed_path.parent.mkdir(parents=True)
    malformed_path.write_text("{not json")
    os.utime(malformed_path, (3000, 3000))
    list_path = plan_project_env / ".snodo" / "jobs" / "j_list" / "state.json"
    list_path.parent.mkdir(parents=True)
    list_path.write_text(json.dumps(["not", "a", "dict"]))
    os.utime(list_path, (4000, 4000))
    partial_path = plan_project_env / ".snodo" / "jobs" / "j_partial" / "state.json"
    partial_path.parent.mkdir(parents=True)
    partial_path.write_text(json.dumps({"halt": "not a dict"}))
    os.utime(partial_path, (5000, 5000))

    real_read_text = Path.read_text

    def guarded_read_text(self, *args, **kwargs):
        if self == bad_path:
            raise OSError("permission denied")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", guarded_read_text)

    assert _halt_outcome_from_task_state(session, "task_1_1") == "blocker"


def test_halt_outcome_returns_none_when_no_job_matches(plan_project_env):
    """A job history with no matching halt returns None."""
    from snodo.cli.commands.plan_run import _halt_outcome_from_task_state

    session = SimpleNamespace(project_root=plan_project_env)
    _write_halt_job(plan_project_env, "j_other", "task_2_1", "blocker", mtime=1000)
    job_dir = plan_project_env / ".snodo" / "jobs" / "j_nohalt"
    job_dir.mkdir(parents=True)
    (job_dir / "state.json").write_text("{}")

    assert _halt_outcome_from_task_state(session, "task_1_1") is None


def test_concurrent_job_failure_names_engine_outcome(plan_project_env, capsys):
    """The concurrent path names the outcome the engine recorded, not a generic FAILED."""
    from snodo.infrastructure.config import LlmConfig, CoderConfig
    from snodo.infrastructure.state import ProjectState, write_state
    from snodo.jobs import JobManager
    from snodo.protocols import _TEMPLATE_PROTOCOLS
    from snodo.infrastructure.session import SessionManager

    protocol = _TEMPLATE_PROTOCOLS["solo"]
    mode = protocol.modes[0].mode_id
    write_state(plan_project_env, ProjectState(current_mode=mode))

    session_mgr = SessionManager(sessions_dir=plan_project_env / ".snodo" / "sessions")
    session = session_mgr.create_session(mode, str(plan_project_env))
    session_mgr.update_decision(session.session_id, "halt", {
        "task_1_a": {
            "task_id": "task_1_a",
            "halt_type": "validator_error",
            "final_decision": "validator_error",
        }
    })

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_multi_task_wave_plan(planner, "conc_outcome_plan")
    args = _make_plan_args(plan_name, session_manager=session_mgr)

    protocol_content = """
protocol_id: "conc_outcome_p"
name: "Concurrent Outcome Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
    tools: ["edit"]
    validators: ["quality"]
    concurrency: 2
validators:
  - validator_id: "quality"
    validator_type: "quality"
    criteria: ["Pass quality"]
disagreement_policy: "unanimous"
""".strip()
    (plan_project_env / ".snodo" / "protocol.yml").write_text(protocol_content)

    submitted = {}

    def mock_submit(self, task_args):
        job_id = f"j_{task_args['task_id']}"
        submitted[job_id] = task_args
        return job_id

    def mock_get_status(self, job_id):
        task_info = submitted.get(job_id, {})
        if task_info.get("task_id") == "task_1_a":
            return {"status": "failed", "exit_code": 1, "error": "validator timed out"}
        return {"status": "completed", "exit_code": 0}

    custom_cfg = LlmConfig(coder=CoderConfig(concurrency=2))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=custom_cfg):
        with patch.object(JobManager, "submit", mock_submit):
            with patch.object(JobManager, "get_status", mock_get_status):
                result = _run_plan(args)

    assert result == 1
    err = capsys.readouterr().err
    assert "[task_1_a] VALIDATOR ERROR" in err
    status = planner.get_status(plan_name)
    assert status["tasks"]["task_1_a"]["status"] == "errored"
    assert status["tasks"]["task_1_b"]["status"] == "completed"


def test_task_outcome_line_labels():
    """The report line labels each mapped outcome and the no-record fallback."""
    from snodo.cli.commands.plan_run import _task_outcome_line

    assert _task_outcome_line("t1", "blocker") == "[t1] BLOCKED in"
    assert _task_outcome_line("t1", "escalate") == "[t1] ESCALATED in"
    assert _task_outcome_line("t1", "validator_error") == "[t1] VALIDATOR ERROR in"
    assert _task_outcome_line("t1", "internal_error") == "[t1] INTERNAL ERROR in"
    assert _task_outcome_line("t1", None) == "[t1] FAILED in"


# ---------------------------------------------------------------------------
# Concurrency and Wave Independence Tests
# ---------------------------------------------------------------------------

def _create_multi_task_wave_plan(planner: PlannerMCP, name: str = "parallel_plan"):
    import json
    import yaml

    plan_dir = planner.plans_dir / name
    plan_dir.mkdir(parents=True, exist_ok=True)

    plan_data = {
        "name": name,
        "intent": "Build parallel tasks",
        "waves": [
            {
                "id": "1",
                "tasks": ["task_1_a", "task_1_b"],
                "depends_on": [],
            },
        ],
    }
    status_data = {
        "plan_name": name,
        "tasks": {
            "task_1_a": {"status": "pending"},
            "task_1_b": {"status": "pending"},
        },
    }

    (plan_dir / "plan.yml").write_text(yaml.dump(plan_data))
    (plan_dir / "status.json").write_text(json.dumps(status_data, indent=2))

    wave1_dir = plan_dir / "wave_1"
    wave1_dir.mkdir(parents=True, exist_ok=True)
    (wave1_dir / "task_1_a_task.md").write_text("Spec for task 1.a")
    (wave1_dir / "task_1_b_task.md").write_text("Spec for task 1.b")

    return name, plan_data, status_data


def test_concurrent_wave_tasks_run_in_parallel_and_both_merge(plan_project_env):
    """A wave with two independent tasks under a limit of two runs them concurrently as separate jobs and both complete."""
    from snodo.infrastructure.config import LlmConfig, CoderConfig
    from snodo.jobs import JobManager

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_multi_task_wave_plan(planner, "concurrent_plan")

    protocol_content = """
protocol_id: "concurrent_p"
name: "Concurrent Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
    tools: ["edit"]
    validators: ["quality"]
    concurrency: 2
validators:
  - validator_id: "quality"
    validator_type: "quality"
    criteria: ["Pass quality"]
disagreement_policy: "unanimous"
""".strip()
    (plan_project_env / ".snodo" / "protocol.yml").write_text(protocol_content)

    args = _make_plan_args(plan_name)

    submitted_jobs = {}
    active = 0
    max_active = 0

    def mock_submit(self, task_args):
        nonlocal active, max_active
        job_id = f"j_{len(submitted_jobs) + 1:04x}"
        active += 1
        if active > max_active:
            max_active = active
        submitted_jobs[job_id] = task_args
        return job_id

    def mock_get_status(self, job_id):
        nonlocal active
        return {
            "status": "completed",
            "exit_code": 0,
            "id": job_id,
            "task": submitted_jobs.get(job_id, {}),
        }

    custom_cfg = LlmConfig(coder=CoderConfig(concurrency=2))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=custom_cfg):
        with patch.object(JobManager, "submit", mock_submit):
            with patch.object(JobManager, "get_status", mock_get_status):
                result = _run_plan(args)

    assert result == 0
    assert max_active == 2
    assert len(submitted_jobs) == 2
    tasks_in_jobs = {args["task_id"] for args in submitted_jobs.values()}
    assert tasks_in_jobs == {"task_1_a", "task_1_b"}

    status = planner.get_status(plan_name)
    assert status["tasks"]["task_1_a"]["status"] == "completed"
    assert status["tasks"]["task_1_b"]["status"] == "completed"


def test_concurrent_wave_tasks_run_as_separate_jobs_in_filesystem(plan_project_env):
    """Concurrent wave tasks spawn separate job directories with their own task specs."""
    from snodo.infrastructure.config import LlmConfig, CoderConfig
    from snodo.jobs import JobManager

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_multi_task_wave_plan(planner, "jobs_fs_plan")

    protocol_content = """
protocol_id: "concurrent_p"
name: "Concurrent Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
    tools: ["edit"]
    validators: ["quality"]
    concurrency: 2
validators:
  - validator_id: "quality"
    validator_type: "quality"
    criteria: ["Pass quality"]
disagreement_policy: "unanimous"
""".strip()
    (plan_project_env / ".snodo" / "protocol.yml").write_text(protocol_content)

    args = _make_plan_args(plan_name)

    submitted_job_ids = []
    submitted_args = []

    real_submit = JobManager.submit

    def tracking_submit(self, task_args):
        with patch("snodo.infrastructure.worktree.create_worktree", return_value=plan_project_env):
            with patch("snodo.jobs.runner.spawn_background", return_value=99999):
                job_id = real_submit(self, task_args)
                submitted_job_ids.append(job_id)
                submitted_args.append(task_args)
                # Write a completed state so polling sees it finished
                self._save_state(self._job_dir(job_id), {
                    "status": "completed",
                    "exit_code": 0,
                    "pid": 99999,
                })
                return job_id

    custom_cfg = LlmConfig(coder=CoderConfig(concurrency=2))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=custom_cfg):
        with patch.object(JobManager, "submit", tracking_submit):
            with patch.dict("os.environ", {"SNODO_JOB_ID": "j_planparent"}):
                result = _run_plan(args)

    assert result == 0
    assert len(submitted_job_ids) == 2
    assert submitted_job_ids[0] != submitted_job_ids[1]
    # Each task a plan run spawns names the plan-run job that owns it.
    assert all(a.get("parent_job") == "j_planparent" for a in submitted_args)

    # Verify each job exists in .snodo/jobs/ with task.json
    manager = JobManager(str(plan_project_env))
    for j_id in submitted_job_ids:
        job_dir = manager.jobs_dir / j_id
        assert job_dir.is_dir()
        task_info = manager._load_task(job_dir)
        assert task_info["task_id"] in ("task_1_a", "task_1_b")
        assert task_info["parent_job"] == "j_planparent"


def test_task_output_is_retrievable_per_task_after_wave(plan_project_env):
    """A task's output logs are isolated and retrievable per task/job after wave execution."""
    from snodo.infrastructure.config import LlmConfig, CoderConfig
    from snodo.jobs import JobManager

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_multi_task_wave_plan(planner, "logs_plan")

    protocol_content = """
protocol_id: "concurrent_p"
name: "Concurrent Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
    tools: ["edit"]
    validators: ["quality"]
    concurrency: 2
validators:
  - validator_id: "quality"
    validator_type: "quality"
    criteria: ["Pass quality"]
disagreement_policy: "unanimous"
""".strip()
    (plan_project_env / ".snodo" / "protocol.yml").write_text(protocol_content)

    args = _make_plan_args(plan_name)

    submitted_job_ids = []
    real_submit = JobManager.submit

    def tracking_submit(self, task_args):
        with patch("snodo.infrastructure.worktree.create_worktree", return_value=plan_project_env):
            with patch("snodo.jobs.runner.spawn_background", return_value=99999):
                job_id = real_submit(self, task_args)
                submitted_job_ids.append(job_id)
                # Write stdout log specific to this task
                job_dir = self._job_dir(job_id)
                (job_dir / "stdout.log").write_text(f"Output log for {task_args['task_id']}\n")
                (job_dir / "stderr.log").write_text(f"Error log for {task_args['task_id']}\n")
                self._save_state(job_dir, {
                    "status": "completed",
                    "exit_code": 0,
                    "pid": 99999,
                })
                return job_id

    custom_cfg = LlmConfig(coder=CoderConfig(concurrency=2))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=custom_cfg):
        with patch.object(JobManager, "submit", tracking_submit):
            result = _run_plan(args)

    assert result == 0
    manager = JobManager(str(plan_project_env))
    for j_id in submitted_job_ids:
        task_info = manager._load_task(manager._job_dir(j_id))
        tid = task_info["task_id"]
        stdout_log = manager.get_logs(j_id, stream="stdout")
        assert f"Output log for {tid}" in stdout_log
        stderr_log = manager.get_logs(j_id, stream="stderr")
        assert f"Error log for {tid}" in stderr_log


def test_sequential_wave_tasks_under_limit_one(plan_project_env):
    """A limit of one preserves sequential execution."""
    import threading
    import time
    from snodo.infrastructure.config import LlmConfig, CoderConfig

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_multi_task_wave_plan(planner, "seq_plan")

    args = _make_plan_args(plan_name)

    lock = threading.Lock()
    active = 0
    max_active = 0
    completed = []

    def mock_execute_task(a, protocol, task, model):
        nonlocal active, max_active
        with lock:
            active += 1
            if active > max_active:
                max_active = active
        time.sleep(0.02)
        with lock:
            active -= 1
            completed.append(task.id)
        return 0

    custom_cfg = LlmConfig(coder=CoderConfig(concurrency=1))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=custom_cfg):
        with patch("snodo.cli.commands.run_cmd._execute_task", side_effect=mock_execute_task):
            result = _run_plan(args)

    assert result == 0
    assert max_active == 1
    assert completed == ["task_1_a", "task_1_b"]

    status = planner.get_status(plan_name)
    assert status["tasks"]["task_1_a"]["status"] == "completed"
    assert status["tasks"]["task_1_b"]["status"] == "completed"


def test_lower_of_mode_ceiling_and_config_capacity_wins(plan_project_env):
    """The effective concurrency limit is the smaller of mode ceiling and config capacity."""
    from snodo.infrastructure.config import LlmConfig, CoderConfig
    from snodo.jobs import JobManager

    planner = PlannerMCP(plan_project_env)

    # 1. Mode ceiling = 1, Config capacity = 3 -> effective = 1 (sequential)
    plan_name, _, _ = _create_multi_task_wave_plan(planner, "lower_limit_1")
    args = _make_plan_args(plan_name)

    executed_seq = []

    def mock_execute_task(a, protocol, task, model):
        executed_seq.append(task.id)
        return 0

    cfg_3 = LlmConfig(coder=CoderConfig(concurrency=3))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=cfg_3):
        with patch("snodo.cli.commands.run_cmd._execute_task", side_effect=mock_execute_task):
            result = _run_plan(args)
    assert result == 0
    assert executed_seq == ["task_1_a", "task_1_b"]

    # 2. Mode ceiling = 3, Config capacity = 1 -> effective = 1 (sequential)
    protocol_content = """
protocol_id: "ceil_3_p"
name: "Ceiling 3 Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
    tools: ["edit"]
    validators: ["quality"]
    concurrency: 3
validators:
  - validator_id: "quality"
    validator_type: "quality"
    criteria: ["Pass quality"]
disagreement_policy: "unanimous"
""".strip()
    (plan_project_env / ".snodo" / "protocol.yml").write_text(protocol_content)

    plan_name2, _, _ = _create_multi_task_wave_plan(planner, "lower_limit_2")
    args2 = _make_plan_args(plan_name2)

    executed_seq2 = []

    def mock_execute_task2(a, protocol, task, model):
        executed_seq2.append(task.id)
        return 0

    cfg_1 = LlmConfig(coder=CoderConfig(concurrency=1))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=cfg_1):
        with patch("snodo.cli.commands.run_cmd._execute_task", side_effect=mock_execute_task2):
            result = _run_plan(args2)
    assert result == 0
    assert executed_seq2 == ["task_1_a", "task_1_b"]

    # 3. Mode ceiling = 3, Config capacity = 2 -> effective = 2 (concurrent jobs)
    plan_name3, _, _ = _create_multi_task_wave_plan(planner, "lower_limit_3")
    args3 = _make_plan_args(plan_name3)

    submitted = []

    def mock_submit(self, task_args):
        job_id = f"j_test_{len(submitted)}"
        submitted.append(task_args["task_id"])
        return job_id

    def mock_get_status(self, job_id):
        return {"status": "completed", "exit_code": 0}

    cfg_2 = LlmConfig(coder=CoderConfig(concurrency=2))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=cfg_2):
        with patch.object(JobManager, "submit", mock_submit):
            with patch.object(JobManager, "get_status", mock_get_status):
                result = _run_plan(args3)
    assert result == 0
    assert sorted(submitted) == ["task_1_a", "task_1_b"]


def test_failing_task_does_not_prevent_siblings_from_completing(plan_project_env):
    """A failing task in a wave fails alone and does not prevent its siblings from completing."""
    from snodo.infrastructure.config import LlmConfig, CoderConfig
    from snodo.jobs import JobManager

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_multi_task_wave_plan(planner, "fail_plan")

    protocol_content = """
protocol_id: "fail_p"
name: "Fail Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
    tools: ["edit"]
    validators: ["quality"]
    concurrency: 2
validators:
  - validator_id: "quality"
    validator_type: "quality"
    criteria: ["Pass quality"]
disagreement_policy: "unanimous"
""".strip()
    (plan_project_env / ".snodo" / "protocol.yml").write_text(protocol_content)

    args = _make_plan_args(plan_name)

    submitted = {}

    def mock_submit(self, task_args):
        job_id = f"j_fail_{task_args['task_id']}"
        submitted[job_id] = task_args
        return job_id

    def mock_get_status(self, job_id):
        task_info = submitted.get(job_id, {})
        if task_info.get("task_id") == "task_1_a":
            return {"status": "failed", "exit_code": 1, "error": "test failure"}
        return {"status": "completed", "exit_code": 0}

    custom_cfg = LlmConfig(coder=CoderConfig(concurrency=2))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=custom_cfg):
        with patch.object(JobManager, "submit", mock_submit):
            with patch.object(JobManager, "get_status", mock_get_status):
                result = _run_plan(args)

    assert result == 1  # Plan reports failure because task_1_a failed

    status = planner.get_status(plan_name)
    assert status["tasks"]["task_1_a"]["status"] == "blocked"
    # Sibling task_1_b ran and completed successfully!
    assert status["tasks"]["task_1_b"]["status"] == "completed"


def test_interactive_refuses_concurrency_loudly(plan_project_env, capsys):
    """--interactive is incompatible with concurrency > 1 and must be refused loudly."""
    from snodo.infrastructure.config import LlmConfig, CoderConfig

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_multi_task_wave_plan(planner, "interactive_plan")

    protocol_content = """
protocol_id: "interactive_p"
name: "Interactive Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
    tools: ["edit"]
    validators: ["quality"]
    concurrency: 2
validators:
  - validator_id: "quality"
    validator_type: "quality"
    criteria: ["Pass quality"]
disagreement_policy: "unanimous"
""".strip()
    (plan_project_env / ".snodo" / "protocol.yml").write_text(protocol_content)

    args = _make_plan_args(plan_name, interactive=True)

    custom_cfg = LlmConfig(coder=CoderConfig(concurrency=2))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=custom_cfg):
        result = _run_plan(args)

    assert result == 1
    err = capsys.readouterr().err
    assert "incompatible with concurrent wave execution" in err


def test_wave_timing_concurrency_overlap_reported(plan_project_env, capsys):
    """Under concurrency 2, tasks overlap if and only if later start precedes earlier finish."""
    import re
    from datetime import datetime
    from snodo.infrastructure.config import LlmConfig, CoderConfig
    from snodo.jobs import JobManager

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_multi_task_wave_plan(planner, "timing_overlap_plan")

    protocol_content = """
protocol_id: "concurrent_p"
name: "Concurrent Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
    tools: ["edit"]
    validators: ["quality"]
    concurrency: 2
validators:
  - validator_id: "quality"
    validator_type: "quality"
    criteria: ["Pass quality"]
disagreement_policy: "unanimous"
""".strip()
    (plan_project_env / ".snodo" / "protocol.yml").write_text(protocol_content)

    args = _make_plan_args(plan_name)

    # Base timestamp: 2026-09-03 12:00:00
    t0 = 1788436800.0
    job_timings = {
        "task_1_a": {"started_at": t0, "completed_at": t0 + 10.0},
        "task_1_b": {"started_at": t0 + 2.0, "completed_at": t0 + 12.0},
    }

    def mock_submit(self, task_args):
        job_id = f"j_time_{task_args['task_id']}"
        return job_id

    def mock_get_status(self, job_id):
        tid = "task_1_a" if "task_1_a" in job_id else "task_1_b"
        timing = job_timings[tid]
        return {
            "status": "completed",
            "exit_code": 0,
            "started_at": timing["started_at"],
            "completed_at": timing["completed_at"],
        }

    custom_cfg = LlmConfig(coder=CoderConfig(concurrency=2))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=custom_cfg):
        with patch.object(JobManager, "submit", mock_submit):
            with patch.object(JobManager, "get_status", mock_get_status):
                result = _run_plan(args)

    assert result == 0
    out = capsys.readouterr().out

    # Check task lines have timings and YYYY-MM-DD HH:MM:SS timestamps
    task_a_match = re.search(
        r"\[task_1_a\] completed \(job \S+\) in (\d+\.\d+)s \(started (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}), finished (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\)",
        out,
    )
    assert task_a_match is not None, f"task_1_a timing line not matched in output:\n{out}"

    task_b_match = re.search(
        r"\[task_1_b\] completed \(job \S+\) in (\d+\.\d+)s \(started (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}), finished (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\)",
        out,
    )
    assert task_b_match is not None, f"task_1_b timing line not matched in output:\n{out}"

    wave_match = re.search(r"Wave 1 total: (\d+\.\d+)s", out)
    assert wave_match is not None, f"Wave 1 total not matched in output:\n{out}"

    task_a_dur = float(task_a_match.group(1))
    task_b_dur = float(task_b_match.group(1))
    assert task_a_dur == 10.0
    assert task_b_dur == 10.0

    start_a = datetime.strptime(task_a_match.group(2), "%Y-%m-%d %H:%M:%S")
    finish_a = datetime.strptime(task_a_match.group(3), "%Y-%m-%d %H:%M:%S")
    start_b = datetime.strptime(task_b_match.group(2), "%Y-%m-%d %H:%M:%S")
    finish_b = datetime.strptime(task_b_match.group(3), "%Y-%m-%d %H:%M:%S")

    # Assert interval intersection: later start precedes earlier finish
    latest_start = max(start_a, start_b)
    earliest_finish = min(finish_a, finish_b)
    assert latest_start < earliest_finish, f"Intervals [{start_a}, {finish_a}] and [{start_b}, {finish_b}] do not overlap"


def test_wave_timing_sequential_shape_identical(plan_project_env, capsys):
    """Under concurrency 1, sequential execution reports identical output shape with timestamps and total."""
    import re
    import time
    from snodo.infrastructure.config import LlmConfig, CoderConfig

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_multi_task_wave_plan(planner, "timing_seq_plan")

    args = _make_plan_args(plan_name)

    def mock_execute_task(a, protocol, task, model):
        time.sleep(0.04)
        return 0

    custom_cfg = LlmConfig(coder=CoderConfig(concurrency=1))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=custom_cfg):
        with patch("snodo.cli.commands.run_cmd._execute_task", side_effect=mock_execute_task):
            result = _run_plan(args)

    assert result == 0
    out = capsys.readouterr().out

    task_a_match = re.search(
        r"\[task_1_a\] completed in (\d+\.\d+)s \(started (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}), finished (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\)",
        out,
    )
    assert task_a_match is not None, f"task_1_a timing line not matched in output:\n{out}"

    task_b_match = re.search(
        r"\[task_1_b\] completed in (\d+\.\d+)s \(started (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}), finished (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\)",
        out,
    )
    assert task_b_match is not None, f"task_1_b timing line not matched in output:\n{out}"

    wave_match = re.search(r"Wave 1 total: (\d+\.\d+)s", out)
    assert wave_match is not None, f"Wave 1 total not matched in output:\n{out}"


def test_wave_timing_failed_task_reported(plan_project_env, capsys):
    """Failed tasks report execution elapsed time and start/finish timestamps."""
    import re
    import time
    from snodo.infrastructure.config import LlmConfig, CoderConfig

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_multi_task_wave_plan(planner, "timing_fail_plan")

    args = _make_plan_args(plan_name)

    def mock_execute_task(a, protocol, task, model):
        time.sleep(0.03)
        return 1  # Failure

    custom_cfg = LlmConfig(coder=CoderConfig(concurrency=1))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=custom_cfg):
        with patch("snodo.cli.commands.run_cmd._execute_task", side_effect=mock_execute_task):
            result = _run_plan(args)

    assert result == 1
    err = capsys.readouterr().err

    fail_match = re.search(
        r"\[task_1_a\] FAILED in (\d+\.\d+)s \(started (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}), finished (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\)",
        err,
    )
    assert fail_match is not None, f"Failed task timing not matched in stderr:\n{err}"


def test_format_duration_hours_bucket():
    """_format_duration includes seconds, minutes, and hours buckets."""
    from snodo.cli.commands.plan_run import _format_duration

    assert _format_duration(7000.0) == "1h 56m 40.0s"
    assert _format_duration(45.2) == "45.2s"
    assert _format_duration(125.0) == "2m 5.0s"
    assert _format_duration(3600.0) == "1h 0m 0.0s"
    assert _format_duration(0.0) == "0.0s"
    assert _format_duration(-5.0) == "0.0s"


def test_format_timestamp_day_boundary():
    """_format_timestamp includes YYYY-MM-DD and captures transitions across midnight."""
    import time
    from datetime import datetime
    from snodo.cli.commands.plan_run import _format_timestamp

    dt1 = datetime(2026, 9, 3, 22, 30, 0)
    dt2 = datetime(2026, 9, 4, 2, 30, 0)
    ts1 = time.mktime(dt1.timetuple())
    ts2 = time.mktime(dt2.timetuple())

    assert _format_timestamp(ts1) == "2026-09-03 22:30:00"
    assert _format_timestamp(ts2) == "2026-09-04 02:30:00"
    assert _format_timestamp(None) == "N/A"


def test_plan_run_reports_complete_unmerged_when_task_returns_2(plan_project_env, capsys):
    """When a task returns exit code 2 (unmerged), report complete (unmerged) and record status 'unmerged'."""
    from snodo.infrastructure.config import LlmConfig, CoderConfig

    planner = PlannerMCP(plan_project_env)
    plan_name = "unmerged_plan"
    _create_mock_plan(planner, plan_name)
    args = _make_plan_args(plan_name)

    custom_cfg = LlmConfig(coder=CoderConfig(concurrency=1))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=custom_cfg):
        with patch("snodo.cli.commands.run_cmd._execute_task", return_value=2):
            result = _run_plan(args)

    assert result == 1
    err = capsys.readouterr().err
    assert "complete (unmerged)" in err
    assert "FAILED" not in err

    status = planner.get_status(plan_name)
    assert status["tasks"]["task_1_1"]["status"] == "unmerged"


def test_plan_run_resumes_unmerged_task_via_fast_path(plan_project_env, capsys):
    """A task with status 'unmerged' attempts fast-path merge without re-running _execute_task."""
    from snodo.infrastructure.config import LlmConfig, CoderConfig

    planner = PlannerMCP(plan_project_env)
    plan_name = "unmerged_resume_plan"
    _create_mock_plan(planner, plan_name)
    planner.update_status(plan_name, "task_1_1", "unmerged")

    args = _make_plan_args(plan_name, wave=1)

    custom_cfg = LlmConfig(coder=CoderConfig(concurrency=1))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=custom_cfg):
        with patch("snodo.cli.commands.run_cmd._try_merge_unmerged_task", return_value=True) as mock_merge:
            with patch("snodo.cli.commands.run_cmd._execute_task") as mock_exec:
                result = _run_plan(args)

    assert result == 0
    assert mock_merge.called
    assert not mock_exec.called
    out = capsys.readouterr().out
    assert "unmerged branch found; attempting fast-path merge" in out
    assert "[task_1_1] completed" in out

    status = planner.get_status(plan_name)
    assert status["tasks"]["task_1_1"]["status"] == "completed"


def test_concurrent_plan_run_handles_unmerged_and_resumes(plan_project_env, capsys):
    """Concurrent plan execution marks unmerged on job exit code 2 and fast-path resumes."""
    from snodo.infrastructure.config import LlmConfig, CoderConfig
    from snodo.jobs import JobManager

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_multi_task_wave_plan(planner, "concurrent_unmerged_plan")

    protocol_content = """
protocol_id: "concurrent_p"
name: "Concurrent Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
    tools: ["edit"]
    validators: ["quality"]
    concurrency: 2
validators:
  - validator_id: "quality"
    validator_type: "quality"
    criteria: ["Pass quality"]
disagreement_policy: "unanimous"
""".strip()
    (plan_project_env / ".snodo" / "protocol.yml").write_text(protocol_content)

    args = _make_plan_args(plan_name)

    submitted = {}

    def mock_submit(self, task_args):
        job_id = f"j_unmerged_{task_args['task_id']}"
        submitted[job_id] = task_args
        return job_id

    def mock_get_status(self, job_id):
        task_info = submitted.get(job_id, {})
        if task_info.get("task_id") == "task_1_a":
            return {"status": "unmerged", "exit_code": 2, "started_at": 100.0, "completed_at": 105.0}
        return {"status": "completed", "exit_code": 0, "started_at": 100.0, "completed_at": 104.0}

    custom_cfg = LlmConfig(coder=CoderConfig(concurrency=2))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=custom_cfg):
        with patch.object(JobManager, "submit", mock_submit):
            with patch.object(JobManager, "get_status", mock_get_status):
                result = _run_plan(args)

    assert result == 1
    err = capsys.readouterr().err
    assert "complete (unmerged)" in err

    status = planner.get_status(plan_name)
    assert status["tasks"]["task_1_a"]["status"] == "unmerged"
    assert status["tasks"]["task_1_b"]["status"] == "completed"

    # Now resume the plan: task_1_a should fast-path merge and not submit a job
    submitted.clear()
    with patch("snodo.infrastructure.config.load_llm_config", return_value=custom_cfg):
        with patch("snodo.cli.commands.run_cmd._try_merge_unmerged_task", return_value=True) as mock_merge:
            with patch.object(JobManager, "submit", mock_submit):
                with patch.object(JobManager, "get_status", mock_get_status):
                    res2 = _run_plan(args)

    assert res2 == 0
    assert mock_merge.called
    assert not submitted
    status2 = planner.get_status(plan_name)
    assert status2["tasks"]["task_1_a"]["status"] == "completed"


def _init_git_project(project_dir):
    """Init a git repo in *project_dir* with one commit on a branch named main."""
    from git import Repo

    repo = Repo.init(str(project_dir))
    repo.config_writer().set_value("user", "name", "Test User").release()
    repo.config_writer().set_value("user", "email", "test@example.com").release()
    (project_dir / "README.md").write_text("# Project\n")
    repo.index.add(["README.md"])
    repo.index.commit("Initial commit")
    repo.git.branch("-M", "main")
    return repo


def _merge_task_branch_by_hand(repo, project_dir, task_id, spec, filename):
    """Create *task_id*'s branch, commit work, and merge it into main by hand."""
    from snodo.infrastructure.worktree import task_branch_name

    branch = task_branch_name(task_id, spec)
    repo.create_head(branch).checkout()
    (project_dir / filename).write_text("done\n")
    repo.index.add([filename])
    repo.index.commit(f"Do {task_id}")
    repo.heads["main"].checkout()
    repo.git.merge(branch)
    return branch


def test_plan_run_hand_merged_unmerged_task_is_completed_not_dispatched(plan_project_env, capsys):
    """An unmerged task whose branch was merged by hand is recorded done, not re-run."""
    from snodo.infrastructure.config import LlmConfig, CoderConfig
    from snodo.infrastructure.worktree import task_branch_name

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "hand_merged_plan")
    planner.update_status(plan_name, "task_1_1", "unmerged")

    repo = _init_git_project(plan_project_env)
    spec = "Spec for task 1.1"
    branch = _merge_task_branch_by_hand(repo, plan_project_env, "task_1_1", spec, "work.txt")
    assert branch == task_branch_name("task_1_1", spec)

    args = _make_plan_args(plan_name, wave=1)
    custom_cfg = LlmConfig(coder=CoderConfig(concurrency=1))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=custom_cfg):
        with patch("snodo.cli.commands.run_cmd._execute_task") as mock_exec:
            with patch("snodo.cli.commands.run_cmd._try_merge_unmerged_task") as mock_merge:
                result = _run_plan(args)

    assert result == 0
    assert not mock_exec.called
    assert not mock_merge.called
    out = capsys.readouterr().out
    assert "stale 'unmerged' corrected to 'completed'" in out

    entry = planner.get_status(plan_name)["tasks"]["task_1_1"]
    assert entry["status"] == "completed"
    assert entry["corrected_from"] == "unmerged"
    assert "already on main" in entry["corrected_reason"]
    repo.close()


def test_plan_run_genuinely_unmerged_task_still_runs(plan_project_env, capsys):
    """An unmerged task whose branch is not in the base is still dispatched."""
    from snodo.infrastructure.config import LlmConfig, CoderConfig

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "genuinely_unmerged_plan")
    planner.update_status(plan_name, "task_1_1", "unmerged")

    repo = _init_git_project(plan_project_env)
    spec = "Spec for task 1.1"
    from snodo.infrastructure.worktree import task_branch_name
    branch = task_branch_name("task_1_1", spec)
    repo.create_head(branch).checkout()
    (plan_project_env / "wip.txt").write_text("wip\n")
    repo.index.add(["wip.txt"])
    repo.index.commit("WIP")
    repo.heads["main"].checkout()

    args = _make_plan_args(plan_name, wave=1)
    custom_cfg = LlmConfig(coder=CoderConfig(concurrency=1))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=custom_cfg):
        with patch("snodo.cli.commands.run_cmd._execute_task", return_value=0) as mock_exec:
            result = _run_plan(args)

    assert result == 0
    assert mock_exec.called
    entry = planner.get_status(plan_name)["tasks"]["task_1_1"]
    assert entry["status"] == "completed"
    assert "corrected_from" not in entry
    repo.close()


def test_plan_run_unmerged_task_without_branch_is_unaffected(plan_project_env, capsys):
    """An unmerged task with no branch at all keeps today's behaviour."""
    from snodo.infrastructure.config import LlmConfig, CoderConfig

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "no_branch_plan")
    planner.update_status(plan_name, "task_1_1", "unmerged")

    repo = _init_git_project(plan_project_env)

    args = _make_plan_args(plan_name, wave=1)
    custom_cfg = LlmConfig(coder=CoderConfig(concurrency=1))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=custom_cfg):
        with patch("snodo.cli.commands.run_cmd._execute_task", return_value=0) as mock_exec:
            result = _run_plan(args)

    assert result == 0
    assert mock_exec.called
    entry = planner.get_status(plan_name)["tasks"]["task_1_1"]
    assert entry["status"] == "completed"
    assert "corrected_from" not in entry
    repo.close()


def test_concurrent_wave_hand_merged_unmerged_task_is_not_dispatched(plan_project_env, capsys):
    """A concurrent wave's hand-merged task is corrected, not submitted as a job."""
    from snodo.infrastructure.config import LlmConfig, CoderConfig
    from snodo.jobs import JobManager

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_multi_task_wave_plan(planner, "concurrent_hand_merged_plan")
    planner.update_status(plan_name, "task_1_a", "unmerged")

    protocol_content = """
protocol_id: "concurrent_p"
name: "Concurrent Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
    tools: ["edit"]
    validators: ["quality"]
    concurrency: 2
validators:
  - validator_id: "quality"
    validator_type: "quality"
    criteria: ["Pass quality"]
disagreement_policy: "unanimous"
""".strip()
    (plan_project_env / ".snodo" / "protocol.yml").write_text(protocol_content)

    repo = _init_git_project(plan_project_env)
    _merge_task_branch_by_hand(repo, plan_project_env, "task_1_a", "Spec for task 1.a", "a.txt")

    args = _make_plan_args(plan_name)
    submitted = {}

    def mock_submit(self, task_args):
        job_id = f"j_{task_args['task_id']}"
        submitted[job_id] = task_args
        return job_id

    def mock_get_status(self, job_id):
        return {"status": "completed", "exit_code": 0, "started_at": 100.0, "completed_at": 104.0}

    custom_cfg = LlmConfig(coder=CoderConfig(concurrency=2))
    with patch("snodo.infrastructure.config.load_llm_config", return_value=custom_cfg):
        with patch.object(JobManager, "submit", mock_submit):
            with patch.object(JobManager, "get_status", mock_get_status):
                result = _run_plan(args)

    assert result == 0
    tasks_in_jobs = {job["task_id"] for job in submitted.values()}
    assert "task_1_a" not in tasks_in_jobs
    assert "task_1_b" in tasks_in_jobs
    status = planner.get_status(plan_name)
    assert status["tasks"]["task_1_a"]["status"] == "completed"
    assert status["tasks"]["task_1_a"]["corrected_from"] == "unmerged"
    repo.close()


def test_completed_wave_rerun_invokes_delivery_without_dispatching_tasks(capsys):
    from snodo.cli.commands.plan_run import _execute_waves

    planner = SimpleNamespace(get_status=lambda _plan: {"tasks": {"a": "completed", "b": "completed"}})
    args = SimpleNamespace(plan="rerun")
    delivered = []

    failed = _execute_waves(
        [{"id": 1, "tasks": ["a", "b"]}], planner, args, None, None,
        [{"id": 1, "tasks": ["a", "b"]}], False,
        on_wave_complete=lambda: delivered.append(True) or False,
    )

    assert not failed
    assert delivered == [True]
    assert "skipped (completed)" in capsys.readouterr().out


def test_recorded_completion_on_rerun_delivers_integration_to_main(plan_project_env):
    """A hand-recorded final task still crosses the wave delivery boundary."""
    import subprocess
    from snodo.cli.commands.plan_run import _execute_waves
    from snodo.mcp.planner import PlannerMCP

    planner = PlannerMCP(str(plan_project_env))
    plan_name, _, _ = _create_multi_task_wave_plan(planner, "recorded_rerun_plan")
    repo = _init_git_project(plan_project_env)
    integration = "plan/recorded_rerun_plan/integration"
    subprocess.run(["git", "checkout", "-qb", integration], cwd=plan_project_env, check=True)
    (plan_project_env / "integrated.txt").write_text("delivered\n")
    subprocess.run(["git", "add", "integrated.txt"], cwd=plan_project_env, check=True)
    subprocess.run(["git", "commit", "-qm", "integration work"], cwd=plan_project_env, check=True)
    integration_sha = repo.commit(integration).hexsha
    subprocess.run(["git", "checkout", "-q", "main"], cwd=plan_project_env, check=True)
    planner.record_status(plan_name, "task_1_a", "completed", "operator")
    planner.record_status(plan_name, "task_1_b", "completed", "operator")

    def deliver():
        subprocess.run(["git", "merge", "--no-ff", "-qm", "deliver integration", integration], cwd=plan_project_env, check=True)
        return False

    try:
        failed = _execute_waves(
            [{"id": 1, "tasks": ["task_1_a", "task_1_b"]}],
            planner, SimpleNamespace(plan=plan_name), None, None,
            [{"id": 1, "tasks": ["task_1_a", "task_1_b"]}], False,
            on_wave_complete=deliver,
        )
    finally:
        repo.close()

    assert not failed
    ancestry = subprocess.run(
        ["git", "merge-base", "--is-ancestor", integration_sha, "main"], cwd=plan_project_env,
    )
    assert ancestry.returncode == 0
    assert (plan_project_env / "integrated.txt").read_text() == "delivered\n"


def test_completed_wave_rerun_with_nothing_to_deliver_reports_no_change(capsys):
    from snodo.cli.commands.plan_delivery import deliver_healthy_plan_wave

    class Repo:
        heads = {"plan/demo/integration"}

        class git:
            @staticmethod
            def merge_base(*_args, **_kwargs):
                return 0

    class Context:
        def __enter__(self):
            return Repo()

        def __exit__(self, *_args):
            return False

    from snodo.cli.commands import plan_delivery
    from unittest.mock import patch
    protocol = SimpleNamespace(delivery_for=lambda _mode: "local_merge")
    with patch.object(plan_delivery, "open_repo", return_value=Context()):
        failed = deliver_healthy_plan_wave(
            "/tmp/project", "plan/demo/integration", "demo", {}, protocol, "producer", None,
        )
    assert not failed
    assert "already delivered" in capsys.readouterr().out


def test_replaced_blocked_task_wave_starts_from_current_base(plan_project_env):
    """A supported spec replacement dispatches a clean workspace and preserves the old one."""
    from git import Repo
    from snodo.cli.commands.plan_retry import spec_hash_of
    from snodo.cli.commands.retry_workspace import setup_attempt, read_origin

    root = Repo.init(plan_project_env)
    root.config_writer().set_value("user", "name", "Test").release()
    root.config_writer().set_value("user", "email", "test@example.com").release()
    (plan_project_env / "base.txt").write_text("base\n")
    root.index.add(["base.txt"])
    root.index.commit("initial base")
    base_branch = root.active_branch.name
    root.close()

    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "wave_replacement")
    task_id = "task_1_1"
    original = "Spec for task 1.1"
    manager = _setup_session_with_failure(plan_project_env, task_id, spec=original)
    planner.update_status(plan_name, task_id, "blocked")
    old_path = setup_attempt(str(plan_project_env), task_id, original, plan_name=plan_name)
    old_repo = Repo(old_path)
    (Path(old_path) / "leftover.txt").write_text("stale attempt\n")
    old_repo.index.add(["leftover.txt"])
    old_repo.index.commit("stale task work")
    old_branch = old_repo.active_branch.name
    old_repo.close()
    root = Repo(plan_project_env)
    (plan_project_env / "base.txt").write_text("updated base\n")
    root.index.add(["base.txt"])
    current_base = root.index.commit("base advanced").hexsha
    root.close()

    # Exercise the same supported replacement contract as PlannerMCP.replace:
    # write the new spec and update the canonical status hash.
    replacement = "Replacement task spec"
    spec_path = planner.plans_dir / plan_name / "wave_1" / f"{task_id}_task.md"
    spec_path.write_text(replacement)
    status = planner.get_status(plan_name)
    status["tasks"][task_id]["spec_hash"] = spec_hash_of(replacement)
    import json
    (planner.plans_dir / plan_name / "status.json").write_text(json.dumps(status))
    planner.update_status(plan_name, task_id, "pending")

    args = _make_plan_args(plan_name, session_manager=manager)
    protocol = SimpleNamespace(initial_mode="producer", execution=SimpleNamespace(max_retries=3))
    observed = []

    def dispatch(a, _protocol, task, _model):
        fresh = setup_attempt(str(plan_project_env), task.id, task.spec, fresh_start=a.fresh_start,
                              plan_name=plan_name, base=base_branch, task=task)
        observed.append((fresh, a.fresh_start, task.spec))
        return 0

    from snodo.cli.commands.plan_run import _execute_wave_task
    with patch("snodo.cli.commands.run_cmd._execute_task", side_effect=dispatch):
        assert _execute_wave_task(planner, args, protocol, None, "1", task_id)

    fresh_path, fresh_flag, delivered_spec = observed[0]
    assert fresh_flag is True
    assert "Continuation of earlier attempt work" not in delivered_spec
    assert read_origin(str(plan_project_env), task_id)["inherited_work"] is False
    assert (Path(fresh_path) / "base.txt").read_text() == "updated base\n"
    assert Repo(fresh_path).head.commit.hexsha == current_base
    assert not (Path(fresh_path) / "leftover.txt").exists()
    assert Repo(old_path).active_branch.name == old_branch
    assert (Path(old_path) / "leftover.txt").read_text() == "stale attempt\n"


# ---------------------------------------------------------------------------
# Pinned base in plan integration records
# ---------------------------------------------------------------------------

def _git_plan_repo(plan_project_env, plan_name, branch="release"):
    """Create a mock plan in a git repo with a non-default branch ahead of main."""
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, plan_name)
    repo = _init_git_project(plan_project_env)
    repo.git.checkout("-b", branch)
    (plan_project_env / "release.txt").write_text("release\n")
    repo.index.add(["release.txt"])
    repo.index.commit("release work")
    release_sha = repo.head.commit.hexsha
    repo.heads["main"].checkout()
    return planner, plan_name, repo, release_sha


def _seed_integration(planner, plan_name, record, repo, start):
    from snodo.infrastructure.state import atomic_update_json
    from snodo.infrastructure.worktree import worktree_dir

    atomic_update_json(
        planner.plans_dir / plan_name,
        "status.json",
        lambda data: data.update(integration=record),
        strict=True,
    )
    branch = record["branch"]
    if branch not in repo.heads:
        path = worktree_dir(str(planner.project_root)) / plan_name / "integration"
        path.parent.mkdir(parents=True, exist_ok=True)
        repo.git.worktree("add", "-b", branch, str(path), start)


def test_plan_run_creates_integration_from_pinned_branch_and_records_it(plan_project_env, monkeypatch):
    import os
    from snodo.infrastructure.worktree import worktree_dir

    planner, plan_name, repo, release_sha = _git_plan_repo(
        plan_project_env, "pinned_branch_plan",
    )
    monkeypatch.delenv("SNODO_BASE_BRANCH", raising=False)
    monkeypatch.setenv("SNODO_BASE_BRANCH", "release")
    with patch("snodo.cli.commands.plan_run._execute_waves", return_value=False):
        assert _run_plan(_make_plan_args(plan_name, wave=1)) == 0

    status = planner.get_status(plan_name)
    integration = status["integration"]
    branch = integration["branch"]
    assert branch == "plan/pinned_branch_plan/integration"
    assert integration["base_branch"] == "release"
    assert integration["base_sha"] == release_sha
    assert repo.commit(branch).hexsha == release_sha
    assert (worktree_dir(str(plan_project_env)) / "pinned_branch_plan" / "integration" / "release.txt").read_text() == "release\n"
    assert os.environ.get("SNODO_BASE_BRANCH") == "release"
    repo.close()


def test_plan_run_creates_integration_from_pinned_commit(plan_project_env, monkeypatch):
    planner, plan_name, repo, release_sha = _git_plan_repo(
        plan_project_env, "pinned_commit_plan",
    )
    monkeypatch.delenv("SNODO_BASE_BRANCH", raising=False)
    monkeypatch.setenv("SNODO_BASE_BRANCH", release_sha)
    with patch("snodo.cli.commands.plan_run._execute_waves", return_value=False):
        assert _run_plan(_make_plan_args(plan_name, wave=1)) == 0

    integration = planner.get_status(plan_name)["integration"]
    assert integration["base_branch"] == release_sha
    assert integration["base_sha"] == release_sha
    assert repo.commit(integration["branch"]).hexsha == release_sha
    repo.close()


def test_plan_run_resume_reuses_recorded_base_when_unpinned(plan_project_env, monkeypatch):
    import os

    planner, plan_name, repo, release_sha = _git_plan_repo(
        plan_project_env, "resume_base_plan",
    )
    branch = f"plan/{plan_name}/integration"
    _seed_integration(
        planner, plan_name,
        {"branch": branch, "base_sha": release_sha, "base_branch": "release"},
        repo, release_sha,
    )
    monkeypatch.delenv("SNODO_BASE_BRANCH", raising=False)
    observed = []

    def fake_waves(*_args, **_kwargs):
        observed.append(os.environ.get("SNODO_BASE_BRANCH"))
        return False

    with patch("snodo.cli.commands.plan_run._execute_waves", side_effect=fake_waves):
        assert _run_plan(_make_plan_args(plan_name, wave=1)) == 0

    assert observed == ["release"]
    assert "SNODO_BASE_BRANCH" not in os.environ
    integration = planner.get_status(plan_name)["integration"]
    assert integration == {
        "branch": branch, "base_sha": release_sha, "base_branch": "release",
    }
    repo.close()


def test_plan_run_resume_refuses_different_pinned_base(plan_project_env, monkeypatch, capsys):
    planner, plan_name, repo, release_sha = _git_plan_repo(
        plan_project_env, "mismatch_base_plan",
    )
    branch = f"plan/{plan_name}/integration"
    _seed_integration(
        planner, plan_name,
        {"branch": branch, "base_sha": release_sha, "base_branch": "release"},
        repo, release_sha,
    )
    monkeypatch.setenv("SNODO_BASE_BRANCH", "main")
    opened = []
    with patch("snodo.cli.commands.plan_run._execute_waves", side_effect=lambda *a, **k: opened.append(True)):
        assert _run_plan(_make_plan_args(plan_name, wave=1)) == 1

    assert opened == []
    err = capsys.readouterr().err
    assert "release" in err and "main" in err and "cannot change base" in err
    assert planner.get_status(plan_name)["integration"]["base_branch"] == "release"
    repo.close()


def test_plan_run_resume_record_without_base_key_keeps_old_behaviour(plan_project_env, monkeypatch):
    import os

    planner, plan_name, repo, _ = _git_plan_repo(
        plan_project_env, "legacy_record_plan",
    )
    main_sha = repo.commit("main").hexsha
    branch = f"plan/{plan_name}/integration"
    _seed_integration(
        planner, plan_name,
        {"branch": branch, "base_sha": main_sha},
        repo, main_sha,
    )
    monkeypatch.delenv("SNODO_BASE_BRANCH", raising=False)
    observed = []

    def fake_waves(*_args, **_kwargs):
        observed.append(os.environ.get("SNODO_BASE_BRANCH"))
        return False

    with patch("snodo.cli.commands.plan_run._execute_waves", side_effect=fake_waves):
        assert _run_plan(_make_plan_args(plan_name, wave=1)) == 0

    assert observed == [None]
    integration = planner.get_status(plan_name)["integration"]
    assert integration == {"branch": branch, "base_sha": main_sha}
    assert "SNODO_BASE_BRANCH" not in os.environ
    repo.close()


# ---------------------------------------------------------------------------
# Cloud plan graph emissions
# ---------------------------------------------------------------------------

def _set_cloud_sync_enabled(monkeypatch, enabled=True):
    from snodo.infrastructure import cloud_sync

    monkeypatch.setattr(cloud_sync, "_should_sync", lambda config=None: enabled)


@pytest.mark.parametrize(("trigger", "queue"), [("cli", None), ("queue", "nightly")])
def test_plan_run_emits_plan_graph_after_history_events(
    plan_project_env, monkeypatch, trigger, queue
):
    from snodo.infrastructure.audit import AuditLog

    _set_cloud_sync_enabled(monkeypatch)
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, f"graph_{trigger}")
    audit_log = AuditLog(str(plan_project_env / ".snodo" / "audit.log"))
    args = _make_plan_args(plan_name, trigger=trigger, queue=queue)
    args.audit_log = audit_log
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)

    with patch("snodo.cli.commands.run_cmd._execute_task", return_value=0):
        assert _run_plan(args) == 0

    events = audit_log.get_history()
    types = [event.event_type for event in events]
    proposal_index = types.index("plan_proposed")
    run_index = types.index("plan_run")
    assert types[proposal_index + 1] == "plan_graph"
    assert types[run_index + 1] == "plan_graph"
    run_graph = events[run_index + 1]
    assert run_graph.data["plan_name"] == plan_name
    assert run_graph.data["queue"] == queue


def test_plan_run_sync_off_appends_no_plan_graph(plan_project_env, monkeypatch):
    from snodo.infrastructure.audit import AuditLog

    _set_cloud_sync_enabled(monkeypatch, False)
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "graph_off_cli")
    audit_log = AuditLog(str(plan_project_env / ".snodo" / "audit.log"))
    args = _make_plan_args(plan_name, trigger="cli")
    args.audit_log = audit_log

    with patch("snodo.cli.commands.run_cmd._execute_task", return_value=0):
        assert _run_plan(args) == 0

    types = [event.event_type for event in audit_log.get_history()]
    assert "plan_graph" not in types
    assert "plan_proposed" in types and "plan_run" in types


def test_plan_run_failing_helper_leaves_run_unchanged(plan_project_env, monkeypatch):
    from snodo.infrastructure.audit import AuditLog

    _set_cloud_sync_enabled(monkeypatch)
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "graph_boom_cli")
    audit_log = AuditLog(str(plan_project_env / ".snodo" / "audit.log"))
    args = _make_plan_args(plan_name, trigger="cli")
    args.audit_log = audit_log

    with patch(
        "snodo.cli.commands.plan_run.emit_plan_cloud_views",
        side_effect=RuntimeError("cloud views helper exploded"),
    ), patch(
        "snodo.cli.commands.plan_cloud_end.emit_plan_cloud_views",
        side_effect=RuntimeError("cloud views helper exploded"),
    ), patch(
        "snodo.mcp.planner.PlannerMCP._emit_plan_graph",
        return_value=None,
    ), patch("snodo.cli.commands.run_cmd._execute_task", return_value=0):
        assert _run_plan(args) == 0

    types = [event.event_type for event in audit_log.get_history()]
    assert "plan_graph" not in types
    assert "plan_detail" not in types
    assert "plan_proposed" in types and "plan_run" in types
    assert planner.get_status(plan_name)["tasks"]["task_1_1"]["status"] == "completed"


def test_plan_run_emits_cloud_views_at_proposal_and_run_start(
    plan_project_env, monkeypatch,
):
    _set_cloud_sync_enabled(monkeypatch)
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "cloud_views_sites")
    args = _make_plan_args(plan_name, trigger="cli")
    calls = []
    monkeypatch.setattr(
        "snodo.cli.commands.plan_run.emit_plan_cloud_views",
        lambda audit_log, project_root, name, queue=None, force=False: calls.append(
            (name, queue, force)
        ),
    )

    with patch("snodo.cli.commands.run_cmd._execute_task", return_value=0):
        assert _run_plan(args) == 0

    assert calls == [(plan_name, None, False), (plan_name, None, True)]


def test_plan_run_emits_cloud_views_once_when_completed(
    plan_project_env, monkeypatch,
):
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "cloud_views_completed")
    args = _make_plan_args(plan_name, trigger="cli")
    ends = []
    monkeypatch.setattr(
        "snodo.cli.commands.plan_run.emit_plan_end",
        lambda audit_log, project_root, name: ends.append(name),
    )

    with patch("snodo.cli.commands.run_cmd._execute_task", return_value=0):
        assert _run_plan(args) == 0

    assert ends == [plan_name]


def test_plan_run_emits_cloud_views_once_when_stopped(
    plan_project_env, capsys, monkeypatch,
):
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "cloud_views_stopped")
    args = _make_plan_args(plan_name, trigger="cli", wave="99")
    ends = []
    monkeypatch.setattr(
        "snodo.cli.commands.plan_run.emit_plan_end",
        lambda audit_log, project_root, name: ends.append(name),
    )

    assert _run_plan(args) == 1

    assert ends == [plan_name]
    assert "not found in plan" in capsys.readouterr().err
