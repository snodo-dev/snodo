"""Real-Git regression coverage for each Snodo merge and delivery boundary."""

from __future__ import annotations

from types import SimpleNamespace

import pytest


def _repository(tmp_path, *, remote=False):
    from git import Repo

    project = tmp_path / "project"
    project.mkdir()
    repo = Repo.init(project, initial_branch="main")
    repo.config_writer().set_value("user", "name", "Snodo Test").release()
    repo.config_writer().set_value("user", "email", "snodo@example.invalid").release()
    (project / "base.txt").write_text("base\n")
    repo.index.add(["base.txt"])
    base = repo.index.commit("base").hexsha
    if remote:
        bare = Repo.init(tmp_path / "remote.git", bare=True)
        repo.create_remote("origin", str(tmp_path / "remote.git"))
        repo.git.push("-u", "origin", "main")
        bare.close()
    repo.close()
    return project, base


def _branch(project, base, branch, filename):
    from git import Repo

    path = project / f"checkout-{filename}"
    with Repo(str(project)) as repo:
        repo.git.worktree("add", "-b", branch, str(path), base)
    with Repo(str(path)) as worktree:
        (path / filename).write_text("change\n")
        worktree.index.add([filename])
        commit = worktree.index.commit(f"add {filename}").hexsha
    return path, commit


def _verification(audit, task_ref, commit):
    audit.append_event("verification_executed", {
        "op": "verification_executed", "task_ref": task_ref,
        "validator_id": "quality", "returncode": 0, "commit": commit,
        "outcome": "pass", "command": "true",
    })


def _assert_blocked(audit, result):
    assert result[0] != 0
    events = audit.get_history("unverified_merge_blocked")
    assert events
    assert events[-1].data["op"] == "unverified_merge_blocked"


@pytest.mark.parametrize("scope", ["standalone", "plan_task"])
def test_task_branch_merge_requires_exact_commit_verification(tmp_path, scope):
    from snodo.cli.commands.run_merge import _merge_on_success
    from snodo.core.interfaces import Task
    from snodo.infrastructure.audit import AuditLog
    from git import Repo

    project, base = _repository(tmp_path)
    task = Task(id="task_gate", spec="add a file")
    plan_name = "plan-gate" if scope == "plan_task" else None
    from snodo.infrastructure.worktree import task_branch_name
    branch = task_branch_name(task.id, task.spec, plan_name)
    integration_branch = "plan/plan-gate/integration"
    if plan_name:
        _branch(project, base, integration_branch, "integration.txt")
    _path, commit = _branch(project, base, branch, "task.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))

    if plan_name:
        import os
        previous = os.environ.get("SNODO_PLAN_INTEGRATION_BRANCH")
        os.environ["SNODO_PLAN_INTEGRATION_BRANCH"] = integration_branch
    try:
        _assert_blocked(audit, _merge_on_success(str(project), task, 0, None, audit, plan_name=plan_name))
    finally:
        if plan_name:
            if previous is None:
                os.environ.pop("SNODO_PLAN_INTEGRATION_BRANCH", None)
            else:
                os.environ["SNODO_PLAN_INTEGRATION_BRANCH"] = previous
    with Repo(str(project)) as repo:
        assert repo.commit("main").hexsha == base

    _verification(audit, task.id, commit)
    if plan_name:
        import os
        os.environ["SNODO_PLAN_INTEGRATION_BRANCH"] = integration_branch
    try:
        assert _merge_on_success(str(project), task, 0, None, audit, plan_name=plan_name)[0] == 0
    finally:
        if plan_name:
            if previous is None:
                os.environ.pop("SNODO_PLAN_INTEGRATION_BRANCH", None)
            else:
                os.environ["SNODO_PLAN_INTEGRATION_BRANCH"] = previous
    with Repo(str(project)) as repo:
        target = integration_branch if plan_name else "main"
        assert "task.txt" in repo.git.ls_tree("-r", target)
        merged_head = repo.commit(target).hexsha
    from snodo.infrastructure.branch_move_journal import is_snodo_move
    assert is_snodo_move(str(project), target, merged_head, since=0)


def test_replaced_plan_spec_merges_recorded_worktree_branch_with_its_verification(tmp_path):
    """A rerun must not derive the branch from a replacement task spec."""
    from git import Repo
    from snodo.cli.commands.run_merge import _merge_on_success
    from snodo.core.interfaces import Task
    from snodo.infrastructure.audit import AuditLog
    from snodo.infrastructure.worktree import create_worktree

    project, _base = _repository(tmp_path)
    integration_branch = "plan/orchestrators-default-to-plans-2/integration"
    _branch(project, _base, integration_branch, "integration.txt")
    original_spec = "Before starting, open a GitHub issue"
    replaced_spec = "Open issue 726 on snodo-dev/snodo"
    task = Task(id="5.1_consistency_guard", spec=replaced_spec)
    worktree = create_worktree(
        str(project), task.id, original_spec, plan_name="orchestrators-default-to-plans-2",
    )
    (worktree / "task.txt").write_text("verified change\n")
    with Repo(str(worktree)) as repo:
        repo.index.add(["task.txt"])
        commit = repo.index.commit("verified task").hexsha
        task.branch = repo.active_branch.name

    audit = AuditLog(str(tmp_path / "audit.log"))
    _verification(audit, task.id, commit)

    import os
    previous = os.environ.get("SNODO_PLAN_INTEGRATION_BRANCH")
    os.environ["SNODO_PLAN_INTEGRATION_BRANCH"] = integration_branch
    try:
        result = _merge_on_success(
            str(project), task, 0, None, audit,
            plan_name="orchestrators-default-to-plans-2",
        )
    finally:
        if previous is None:
            os.environ.pop("SNODO_PLAN_INTEGRATION_BRANCH", None)
        else:
            os.environ["SNODO_PLAN_INTEGRATION_BRANCH"] = previous

    assert result[0] == 0
    assert result[2] == task.branch
    with Repo(str(project)) as repo:
        assert "task.txt" in repo.git.ls_tree("-r", integration_branch)


def test_plan_task_merge_reports_and_audits_integration_target(tmp_path, monkeypatch, capsys):
    from git import Repo
    from snodo.cli.commands.run_merge import _merge_on_success
    from snodo.core.interfaces import Task
    from snodo.infrastructure.audit import AuditLog
    from snodo.infrastructure.worktree import task_branch_name

    project, base = _repository(tmp_path)
    plan_name = "merge-target-check"
    integration_branch = f"plan/{plan_name}/integration"
    _branch(project, base, integration_branch, "integration.txt")
    task = Task(id="1.1_task_merge", spec="add task content")
    branch = task_branch_name(task.id, task.spec, plan_name)
    _path, commit = _branch(project, base, branch, "task.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    _verification(audit, task.id, commit)
    monkeypatch.setenv("SNODO_PLAN_INTEGRATION_BRANCH", integration_branch)

    result = _merge_on_success(str(project), task, 0, None, audit, plan_name=plan_name)

    assert result[0] == 0
    assert f"✓ Merged {branch} into {integration_branch}" in capsys.readouterr().out
    events = audit.get_history("task_merged")
    assert len(events) == 1
    assert events[0].data["task_ref"] == task.id
    with Repo(str(project)) as repo:
        assert repo.commit("main").hexsha == base
        assert "task.txt" in repo.git.ls_tree("-r", integration_branch)


def test_already_delivered_plan_integration_is_silent_and_unrecorded(tmp_path, capsys):
    from git import Repo
    from snodo.cli.commands.run_merge import _merge_on_success
    from snodo.core.interfaces import Task
    from snodo.infrastructure.audit import AuditLog

    project, base = _repository(tmp_path)
    branch = "plan/already-delivered/integration"
    _path, commit = _branch(project, base, branch, "plan.txt")
    with Repo(str(project)) as repo:
        repo.git.merge(branch, "--no-edit")
        repo.git.checkout("main")
    audit = AuditLog(str(tmp_path / "audit.log"))
    _verification(audit, "already-delivered", commit)

    result = _merge_on_success(
        str(project), Task(id="already-delivered", spec="deliver plan"), 0,
        None, audit, branch_override=branch,
    )

    assert result[0] == 0
    assert "✓ Merged" not in capsys.readouterr().out
    assert not audit.get_history("task_merged")


def test_real_plan_delivery_to_main_reports_once(tmp_path, monkeypatch, capsys):
    from git import Repo
    from snodo.cli.commands.run_merge import _deliver_plan_integration
    from snodo.infrastructure.audit import AuditLog

    project, base = _repository(tmp_path)
    plan_name = "real-delivery"
    branch = f"plan/{plan_name}/integration"
    _path, _commit = _branch(project, base, branch, "plan.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    protocol = SimpleNamespace(
        delivery_for=lambda _mode: "local_merge",
        execution=SimpleNamespace(delivery_remote="origin"), metadata={},
        validators=[],
    )

    result = _deliver_plan_integration(
        str(project), branch, plan_name, "deliver content", protocol,
        "producer", audit, integration_path=project,
    )

    assert result == 0
    assert capsys.readouterr().out.count(f"✓ Merged {branch} into the base branch") == 1
    assert len(audit.get_history("task_merged")) == 1
    with Repo(str(project)) as repo:
        assert "plan.txt" in repo.git.ls_tree("-r", "main")


def test_custom_quality_validator_id_is_accepted_without_loosening_evidence(tmp_path):
    from snodo.cli.commands.run_merge import _merge_on_success
    from snodo.compiler.models import Validator
    from snodo.core.interfaces import Task
    from snodo.infrastructure.audit import AuditLog

    project, base = _repository(tmp_path)
    task = Task(id="task_custom_gate", spec="add a file")
    from snodo.infrastructure.worktree import task_branch_name
    branch = task_branch_name(task.id, task.spec)
    _path, commit = _branch(project, base, branch, "task.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    protocol = SimpleNamespace(validators=[Validator(
        validator_id="qa-gate", validator_type="quality",
    )])

    def record(task_ref, sha, outcome="pass", validator_id="qa-gate"):
        audit.append_event("verification_executed", {
            "op": "verification_executed", "task_ref": task_ref,
            "validator_id": validator_id, "returncode": 0 if outcome == "pass" else 1,
            "commit": sha, "outcome": outcome, "command": "true",
        })

    for task_ref, sha, outcome in (
        ("other-task", commit, "pass"),
        (task.id, ("0" if commit[0] != "0" else "1") + commit[1:], "pass"),
        (task.id, commit, "fail"),
    ):
        record(task_ref, sha, outcome)
        assert _merge_on_success(
            str(project), task, 0, None, audit, protocol=protocol,
        )[0] != 0

    record(task.id, commit)
    assert _merge_on_success(
        str(project), task, 0, None, audit, protocol=protocol,
    )[0] == 0


def test_default_quality_validator_id_remains_accepted(tmp_path):
    from snodo.cli.commands.run_merge import _merge_on_success
    from snodo.compiler.models import Validator
    from snodo.core.interfaces import Task
    from snodo.infrastructure.audit import AuditLog

    project, base = _repository(tmp_path)
    task = Task(id="task_default_gate", spec="add a file")
    from snodo.infrastructure.worktree import task_branch_name
    branch = task_branch_name(task.id, task.spec)
    _path, commit = _branch(project, base, branch, "task.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    protocol = SimpleNamespace(validators=[Validator(
        validator_id="quality", validator_type="quality",
    )])
    _verification(audit, task.id, commit)
    assert _merge_on_success(
        str(project), task, 0, None, audit, protocol=protocol,
    )[0] == 0


def test_protocol_without_quality_validator_merges_ungated(tmp_path, capsys):
    from snodo.cli.commands.run_merge import _merge_on_success
    from snodo.compiler.models import Validator
    from snodo.core.interfaces import Task
    from snodo.infrastructure.audit import AuditLog

    project, _base = _repository(tmp_path)
    task = Task(id="task_no_quality_gate", spec="add a file")
    from snodo.infrastructure.worktree import task_branch_name
    branch = task_branch_name(task.id, task.spec)
    _branch(project, _base, branch, "task.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    protocol = SimpleNamespace(validators=[Validator(
        validator_id="security", validator_type="security",
    )])

    assert _merge_on_success(
        str(project), task, 0, None, audit, protocol=protocol,
    )[0] == 0
    notice = capsys.readouterr().err
    assert "ungated" in notice
    assert "no quality validator declared" in notice
    assert not audit.get_history("unverified_merge_blocked")


def test_declared_quality_validator_still_blocks_without_record(tmp_path):
    from snodo.cli.commands.run_merge import _merge_on_success
    from snodo.compiler.models import Validator
    from snodo.core.interfaces import Task
    from snodo.infrastructure.audit import AuditLog

    project, base = _repository(tmp_path)
    task = Task(id="task_declared_quality_gate", spec="add a file")
    from snodo.infrastructure.worktree import task_branch_name
    branch = task_branch_name(task.id, task.spec)
    _branch(project, base, branch, "task.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    protocol = SimpleNamespace(validators=[Validator(
        validator_id="qa-gate", validator_type="quality",
    )])

    assert _merge_on_success(
        str(project), task, 0, None, audit, protocol=protocol,
    )[0] != 0
    assert audit.get_history("unverified_merge_blocked")


def test_no_tests_record_still_merges_ungated(tmp_path, capsys):
    from snodo.cli.commands.run_merge import _merge_on_success
    from snodo.compiler.models import Validator
    from snodo.core.interfaces import Task
    from snodo.infrastructure.audit import AuditLog

    project, base = _repository(tmp_path)
    task = Task(id="task_no_tests_gate", spec="add a file")
    from snodo.infrastructure.worktree import task_branch_name
    branch = task_branch_name(task.id, task.spec)
    _path, commit = _branch(project, base, branch, "task.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    audit.append_event("verification_executed", {
        "op": "verification_executed", "task_ref": task.id,
        "validator_id": "qa-gate", "returncode": 0, "commit": commit,
        "outcome": "no_tests", "command": "no test_command configured",
    })
    protocol = SimpleNamespace(validators=[Validator(
        validator_id="qa-gate", validator_type="quality",
    )])

    assert _merge_on_success(
        str(project), task, 0, None, audit, protocol=protocol,
    )[0] == 0
    assert "ran no tests" in capsys.readouterr().err


def test_fast_path_merge_uses_protocol_validator_and_delivery(tmp_path):
    from git import Repo
    from snodo.cli.commands.run_merge import _try_merge_unmerged_task
    from snodo.compiler.models import Validator
    from snodo.infrastructure.audit import AuditLog
    from snodo.infrastructure.worktree import task_branch_name

    project, base = _repository(tmp_path, remote=True)
    task_id, spec = "task_fast_path", "fast path delivery"
    branch = task_branch_name(task_id, spec)
    _path, commit = _branch(project, base, branch, "fast.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    protocol = SimpleNamespace(
        validators=[Validator(validator_id="qa-gate", validator_type="quality")],
        initial_mode="producer",
        delivery_for=lambda mode: "push_branch" if mode == "producer" else "local_merge",
        execution=SimpleNamespace(delivery_remote="origin"),
        metadata={"provider": "test"},
    )
    audit.append_event("verification_executed", {
        "op": "verification_executed", "task_ref": task_id,
        "validator_id": "qa-gate", "returncode": 0, "commit": commit,
        "outcome": "pass", "command": "true",
    })

    assert _try_merge_unmerged_task(
        str(project), task_id, spec, protocol=protocol, audit_log=audit,
    ) is True
    with Repo(str(project)) as repo:
        assert repo.commit("main").hexsha == base
    with Repo(str(tmp_path / "remote.git")) as remote:
        assert remote.commit(branch).hexsha == commit


def test_fast_path_refuses_without_passing_custom_validator_evidence(tmp_path):
    from snodo.cli.commands.run_merge import _try_merge_unmerged_task
    from snodo.compiler.models import Validator
    from snodo.infrastructure.audit import AuditLog
    from snodo.infrastructure.worktree import task_branch_name

    project, base = _repository(tmp_path)
    task_id, spec = "task_fast_refused", "fast path refusal"
    branch = task_branch_name(task_id, spec)
    _path, commit = _branch(project, base, branch, "fast.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    audit.append_event("verification_executed", {
        "op": "verification_executed", "task_ref": task_id,
        "validator_id": "qa-gate", "returncode": 0, "commit": commit,
        "outcome": "fail", "command": "false",
    })
    protocol = SimpleNamespace(
        validators=[Validator(validator_id="qa-gate", validator_type="quality")],
        initial_mode="producer", delivery_for=lambda _mode: "local_merge",
    )
    assert _try_merge_unmerged_task(
        str(project), task_id, spec, protocol=protocol, audit_log=audit,
    ) is None


@pytest.mark.parametrize("delivery", ["local_merge", "push_branch", "change_request"])
def test_plan_integration_delivery_requires_exact_commit_verification(tmp_path, delivery, monkeypatch):
    from git import Repo
    from snodo.cli.commands.run_merge import _deliver_plan_integration
    from snodo.infrastructure.audit import AuditLog

    project, base = _repository(tmp_path, remote=delivery != "local_merge")
    branch = "plan/demo/integration"
    integration, commit = _branch(project, base, branch, "combined.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    from snodo.compiler.models import Validator
    quality = Validator(validator_id="qa-gate", validator_type="quality", tooling={"test_command": "false"})
    protocol = SimpleNamespace(
        delivery_for=lambda _mode: delivery,
        execution=SimpleNamespace(delivery_remote="origin"),
        metadata={"provider": "test"}, validators=[quality],
    )
    if delivery == "change_request":
        class Provider:
            def create_change_request(self, *_args, **_kwargs):
                return "test-change-request"

        monkeypatch.setattr("snodo.providers.registry.detect_provider", lambda *_: Provider())

    result = _deliver_plan_integration(
        str(project), branch, "demo", "intent", protocol, "producer", audit,
        integration_path=integration,
    )
    assert result == 2
    assert audit.get_history("unverified_merge_blocked")
    quality = quality.model_copy(update={"tooling": {"test_command": "true"}})
    protocol.validators = [quality]
    assert _deliver_plan_integration(
        str(project), branch, "demo", "intent", protocol, "producer", audit,
        integration_path=integration,
    ) == 0
    if delivery == "local_merge":
        with Repo(str(project)) as repo:
            assert "combined.txt" in repo.git.ls_tree("-r", "HEAD")
    else:
        with Repo(str(tmp_path / "remote.git")) as remote:
            assert remote.commit(branch).hexsha == commit


def test_plan_integration_without_quality_validator_delivers_ungated(tmp_path, capsys):
    from git import Repo
    from snodo.cli.commands.run_merge import _deliver_plan_integration
    from snodo.compiler.models import Validator
    from snodo.infrastructure.audit import AuditLog

    project, _base = _repository(tmp_path)
    branch = "plan/no-quality/integration"
    integration, _commit = _branch(project, _base, branch, "combined.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    protocol = SimpleNamespace(
        delivery_for=lambda _mode: "local_merge",
        execution=SimpleNamespace(delivery_remote="origin"),
        metadata={}, validators=[Validator(
            validator_id="security", validator_type="security",
        )],
    )

    assert _deliver_plan_integration(
        str(project), branch, "no-quality", "intent", protocol, "producer", audit,
        integration_path=integration,
    ) == 0
    assert "no quality validator declared" in capsys.readouterr().err
    assert not audit.get_history("verification_executed")
    with Repo(str(project)) as repo:
        assert "combined.txt" in repo.git.ls_tree("-r", "HEAD")


def test_already_delivered_plan_integration_does_not_report_second_merge(tmp_path, capsys):
    from snodo.cli.commands.run_merge import _deliver_plan_integration
    from snodo.compiler.models import Validator
    from snodo.infrastructure.audit import AuditLog

    project, base = _repository(tmp_path)
    branch = "plan/already-delivered/integration"
    integration, _commit = _branch(project, base, branch, "combined.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    protocol = SimpleNamespace(
        delivery_for=lambda _mode: "local_merge",
        execution=SimpleNamespace(delivery_remote="origin"),
        metadata={}, validators=[Validator(validator_id="security", validator_type="security")],
    )

    assert _deliver_plan_integration(
        str(project), branch, "already-delivered", "intent", protocol, "producer", audit,
        integration_path=integration, keep_branch=True,
    ) == 0
    first_output = capsys.readouterr().out
    assert first_output.count("✓ Merged ") == 1

    assert _deliver_plan_integration(
        str(project), branch, "already-delivered", "intent", protocol, "producer", audit,
        integration_path=integration, keep_branch=True,
    ) == 0
    second_output = capsys.readouterr().out
    assert "✓ Merged " not in second_output
    assert len(audit.get_history("task_merged")) == 1


@pytest.mark.parametrize(
    ("record_task", "record_commit", "outcome", "should_merge"),
    [
        ("last-task", "head", "pass", True),
        ("last-task", "base", "pass", False),
        ("unrelated-task", "head", "pass", False),
        ("last-task", "head", "no_tests", True),
    ],
)
def test_plan_integration_uses_same_plan_task_evidence_for_exact_head(
    tmp_path, monkeypatch, record_task, record_commit, outcome, should_merge,
):
    from git import Repo
    from snodo.cli.commands.run_merge import _deliver_plan_integration
    from snodo.compiler.models import Validator
    from snodo.infrastructure.audit import AuditLog
    from snodo.validators.quality import QualityValidator

    project, base = _repository(tmp_path)
    plan_name = "settings-api-keys"
    branch = f"plan/{plan_name}/integration"
    integration, head = _branch(project, base, branch, "combined.txt")
    plan_file = project / ".snodo" / "plans" / plan_name / "plan.yml"
    plan_file.parent.mkdir(parents=True)
    plan_file.write_text("waves:\n  - id: wave-1\n    tasks:\n      - first-task\n      - last-task\n")
    audit = AuditLog(str(tmp_path / "audit.log"))
    audit.append_event("verification_executed", {
        "op": "verification_executed", "task_ref": record_task,
        "validator_id": "qa-gate", "returncode": 0,
        "commit": {"head": head, "base": base}[record_commit],
        "outcome": outcome, "command": "true",
    })
    monkeypatch.setattr(QualityValidator, "evaluate", lambda *_args, **_kwargs: None)
    protocol = SimpleNamespace(
        delivery_for=lambda _mode: "local_merge",
        execution=SimpleNamespace(delivery_remote="origin"),
        metadata={},
        validators=[Validator(validator_id="qa-gate", validator_type="quality")],
    )

    result = _deliver_plan_integration(
        str(project), branch, plan_name, "intent", protocol, "producer", audit,
        integration_path=integration,
    )
    assert (result == 0) is should_merge
    with Repo(str(project)) as repo:
        assert ("combined.txt" in repo.git.ls_tree("-r", "HEAD")) is should_merge


def test_queue_integration_merge_requires_verification_of_queue_head(tmp_path):
    from git import Repo
    from snodo.cli.commands.plan_run import _verify_queue_merge_head
    from snodo.cli.commands.run_merge import _merge_on_success
    from snodo.core.interfaces import Task
    from snodo.infrastructure.audit import AuditLog
    from snodo.compiler.models import Validator

    project, base = _repository(tmp_path)
    branch = "queue/default/integration"
    _path, commit = _branch(project, base, branch, "queued.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    quality = Validator(validator_id="qa-gate", validator_type="quality", tooling={"test_command": "false"})
    protocol = SimpleNamespace(validators=[quality])

    assert not _verify_queue_merge_head(project, project, "queue:default", protocol, audit, branch)
    assert audit.get_history("unverified_merge_blocked")
    with Repo(str(project)) as repo:
        assert repo.commit("main").hexsha == base

    audit.append_event("verification_executed", {
        "op": "verification_executed", "task_ref": "queue:default",
        "validator_id": "qa-gate", "returncode": 0, "commit": commit,
        "outcome": "pass", "command": "true",
    })
    assert _verify_queue_merge_head(project, project, "queue:default", protocol, audit, branch)
    task = Task(id="queue:default", spec="queue integration")
    merged = _merge_on_success(
        project, task, 0, None, audit, branch_override=branch, protocol=protocol,
    )
    assert merged[0] == 0
    with Repo(str(project)) as repo:
        assert "queued.txt" in repo.git.ls_tree("-r", "HEAD")
    verified = [
        event for event in audit.get_history("verification_executed")
        if event.data.get("commit") == commit and event.data.get("outcome") == "pass"
    ]
    assert verified


@pytest.mark.parametrize(
    ("task_ref", "verified_commit_matches", "should_merge"),
    [
        ("task_recovery_gate_fix_1", True, True),
        ("task_recovery_gate_fix_1", False, False),
        ("unrelated-task_fix_1", True, False),
        ("task_recovery_gate_extra_fix_1", True, False),
    ],
)
def test_task_merge_accepts_only_own_recovery_verification(
    tmp_path, task_ref, verified_commit_matches, should_merge,
):
    from git import Repo
    from snodo.cli.commands.run_merge import _merge_on_success
    from snodo.core.interfaces import Task
    from snodo.infrastructure.audit import AuditLog
    from snodo.infrastructure.worktree import task_branch_name

    project, base = _repository(tmp_path)
    task = Task(id="task_recovery_gate", spec="recovery verification")
    branch = task_branch_name(task.id, task.spec)
    _path, commit = _branch(project, base, branch, "recovery.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    verified_commit = commit if verified_commit_matches else base
    _verification(audit, task_ref, verified_commit)

    result = _merge_on_success(str(project), task, 0, None, audit)

    assert (result[0] == 0) is should_merge
    with Repo(str(project)) as repo:
        assert ("recovery.txt" in repo.git.ls_tree("-r", "main")) is should_merge
    if not should_merge:
        blocked = audit.get_history("unverified_merge_blocked")
        assert blocked[-1].data["task_ref"] == task.id


def test_fast_path_merge_accepts_recovery_subtask_verification(tmp_path):
    from git import Repo
    from snodo.cli.commands.run_merge import _try_merge_unmerged_task
    from snodo.compiler.models import Validator
    from snodo.infrastructure.audit import AuditLog
    from snodo.infrastructure.worktree import task_branch_name

    project, base = _repository(tmp_path, remote=True)
    task_id, spec = "task_fast_recovery", "fast path recovery delivery"
    branch = task_branch_name(task_id, spec)
    _path, commit = _branch(project, base, branch, "fast-recovery.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    protocol = SimpleNamespace(
        validators=[Validator(validator_id="qa-gate", validator_type="quality")],
        initial_mode="producer",
        delivery_for=lambda mode: "push_branch" if mode == "producer" else "local_merge",
        execution=SimpleNamespace(delivery_remote="origin"),
        metadata={"provider": "test"},
    )
    audit.append_event("verification_executed", {
        "op": "verification_executed", "task_ref": f"{task_id}_fix_1",
        "validator_id": "qa-gate", "returncode": 0, "commit": commit,
        "outcome": "pass", "command": "true",
    })

    assert _try_merge_unmerged_task(
        str(project), task_id, spec, protocol=protocol, audit_log=audit,
    ) is True
    with Repo(str(tmp_path / "remote.git")) as remote:
        assert remote.commit(branch).hexsha == commit


def test_plan_record_commit_is_journaled_and_noop_is_not(tmp_path):
    from git import Repo
    from snodo.cli.commands.run_merge import _commit_plan_record
    from snodo.infrastructure.branch_move_journal import is_snodo_move

    project, _base = _repository(tmp_path)
    plan_dir = project / ".snodo" / "plans" / "record-me"
    plan_dir.mkdir(parents=True)
    (plan_dir / "plan.yml").write_text("name: record-me\n")

    _commit_plan_record(str(project), "record-me")
    with Repo(str(project)) as repo:
        first_head = repo.head.commit.hexsha
        assert is_snodo_move(str(project), "main", first_head, since=0)

    from snodo.infrastructure.branch_move_journal import _journal_path
    journal = _journal_path(project)
    entries_before = journal.read_text().splitlines()
    _commit_plan_record(str(project), "record-me")
    with Repo(str(project)) as repo:
        assert repo.head.commit.hexsha == first_head
    assert journal.read_text().splitlines() == entries_before


def test_plan_record_commit_failure_does_not_journal_or_fail(tmp_path, monkeypatch):
    from git import Repo
    import snodo.cli.commands.run_merge as run_merge
    from snodo.infrastructure.branch_move_journal import _journal_path

    project, _base = _repository(tmp_path)
    plan_dir = project / ".snodo" / "plans" / "record-failure"
    plan_dir.mkdir(parents=True)
    (plan_dir / "plan.yml").write_text("name: record-failure\n")
    journal = _journal_path(project)
    before = journal.read_text() if journal.exists() else ""
    def fail_index(*_args, **_kwargs):
        raise RuntimeError("simulated plan record commit failure")

    monkeypatch.setattr(run_merge.tempfile, "NamedTemporaryFile", fail_index)
    run_merge._commit_plan_record(str(project), "record-failure")
    with Repo(str(project)) as repo:
        assert repo.head.commit.message.strip() == "base"
    assert (journal.read_text() if journal.exists() else "") == before


def test_unwritable_branch_move_journal_does_not_fail_plan_record_commit(tmp_path, monkeypatch):
    from git import Repo
    import snodo.infrastructure.branch_move_journal as journal
    from snodo.cli.commands.run_merge import _commit_plan_record

    project, _base = _repository(tmp_path)
    plan_dir = project / ".snodo" / "plans" / "journal-unwritable"
    plan_dir.mkdir(parents=True)
    (plan_dir / "plan.yml").write_text("name: journal-unwritable\n")

    def fail_record(*_args, **_kwargs):
        raise OSError("journal is unwritable")

    monkeypatch.setattr(journal, "record_move", fail_record)
    _commit_plan_record(str(project), "journal-unwritable")
    with Repo(str(project)) as repo:
        assert repo.head.commit.message.strip() == "chore: record plan journal-unwritable"


def test_change_request_targets_pinned_base_not_checked_out_branch(tmp_path, monkeypatch):
    from git import Repo
    from snodo.cli.commands.run_merge import _merge_on_success
    from snodo.core.interfaces import Task
    from snodo.infrastructure.audit import AuditLog
    from snodo.infrastructure.worktree import task_branch_name

    project, base = _repository(tmp_path, remote=True)
    with Repo(str(project)) as repo:
        repo.git.branch("release", base)
        repo.git.checkout("main")
    task = Task(id="task_cr_pinned", spec="change request to pinned base")
    branch = task_branch_name(task.id, task.spec)
    _path, commit = _branch(project, base, branch, "feature.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    _verification(audit, task.id, commit)
    calls = []

    class Provider:
        def create_change_request(self, source, title, body, target_branch=None):
            calls.append((source, target_branch))
            return "cr-1"

    monkeypatch.setattr("snodo.providers.registry.detect_provider", lambda *_: Provider())
    monkeypatch.setenv("SNODO_BASE_BRANCH", "release")

    result, preserve, value = _merge_on_success(
        str(project), task, 0, None, audit,
        delivery="change_request", remote="origin",
    )

    assert (result, preserve, value) == (0, False, (branch, "cr-1"))
    assert calls == [(branch, "release")]
    with Repo(str(project)) as repo:
        assert repo.active_branch.name == "main"


@pytest.mark.parametrize("delivery", ["local_merge", "push_branch", "change_request"])
def test_plan_delivery_with_commit_base_keeps_work_on_integration_branch(
    tmp_path, delivery, monkeypatch, capsys,
):
    from git import Repo
    from snodo.cli.commands.run_merge import _deliver_plan_integration
    from snodo.infrastructure.audit import AuditLog

    project, base = _repository(tmp_path, remote=delivery != "local_merge")
    branch = "plan/commit-base/integration"
    integration, commit = _branch(project, base, branch, "combined.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    record = project / ".snodo" / "plans" / "commit-base"
    record.mkdir(parents=True)
    (record / "plan.yml").write_text("name: commit-base\n")
    monkeypatch.setenv("SNODO_BASE_BRANCH", base)
    calls = []

    class Provider:
        def create_change_request(self, *_args, **_kwargs):
            calls.append(_args)
            return "cr-1"

    monkeypatch.setattr("snodo.providers.registry.detect_provider", lambda *_: Provider())
    protocol = SimpleNamespace(
        delivery_for=lambda _mode: delivery,
        execution=SimpleNamespace(delivery_remote="origin"),
        metadata={"provider": "test"}, validators=[],
    )

    result = _deliver_plan_integration(
        str(project), branch, "commit-base", "intent", protocol, "producer", audit,
        integration_path=integration,
    )

    assert result == 0
    output = capsys.readouterr().out
    with Repo(str(project)) as repo:
        assert repo.active_branch.name == "main"
        assert repo.commit("main").hexsha == base
        assert branch in repo.heads
        assert "combined.txt" in repo.git.ls_tree("-r", branch)
        if delivery == "local_merge":
            assert branch in output
            assert "commit" in output
            assert "manual merge" in output
            assert integration.exists()
            assert not audit.get_history("task_merged")
        else:
            with Repo(str(tmp_path / "remote.git")) as remote:
                assert remote.commit(branch).hexsha == commit
            if delivery == "change_request":
                assert not calls
                assert branch in output
                assert "commit" in output
                assert "manual merge" in output


def test_already_delivered_check_uses_pinned_base_not_checked_out_branch(
    tmp_path, monkeypatch, capsys,
):
    from git import Repo
    from snodo.cli.commands import plan_delivery

    project, base = _repository(tmp_path)
    with Repo(str(project)) as repo:
        repo.git.branch("release", base)
    branch = "plan/pinned-delivered/integration"
    _path, _commit = _branch(project, base, branch, "plan.txt")
    with Repo(str(project)) as repo:
        repo.git.checkout("release")
        repo.git.merge(branch, "--no-edit")
        repo.git.checkout("main")
    monkeypatch.setenv("SNODO_BASE_BRANCH", "release")
    calls = []
    monkeypatch.setattr(
        plan_delivery, "_deliver_plan_integration",
        lambda *args, **kwargs: calls.append((args, kwargs)) or 0,
    )
    protocol = SimpleNamespace(
        delivery_for=lambda _mode: "local_merge",
        execution=SimpleNamespace(delivery_remote="origin"),
    )

    assert not plan_delivery.deliver_healthy_plan_wave(
        str(project), branch, "pinned-delivered", {}, protocol, "producer", None,
    )
    assert "already delivered" in capsys.readouterr().out
    assert calls == []


def test_already_delivered_check_does_not_use_head_instead_of_pinned_base(
    tmp_path, monkeypatch,
):
    from git import Repo
    from snodo.cli.commands import plan_delivery

    project, base = _repository(tmp_path)
    with Repo(str(project)) as repo:
        repo.git.branch("release", base)
    branch = "plan/pinned-undelivered/integration"
    _path, _commit = _branch(project, base, branch, "plan.txt")
    with Repo(str(project)) as repo:
        repo.git.merge(branch, "--no-edit")
        repo.git.checkout("main")
    monkeypatch.setenv("SNODO_BASE_BRANCH", "release")
    calls = []
    monkeypatch.setattr(
        plan_delivery, "_deliver_plan_integration",
        lambda *args, **kwargs: calls.append((args, kwargs)) or 0,
    )
    protocol = SimpleNamespace(
        delivery_for=lambda _mode: "local_merge",
        execution=SimpleNamespace(delivery_remote="origin"),
    )

    assert not plan_delivery.deliver_healthy_plan_wave(
        str(project), branch, "pinned-undelivered", {}, protocol, "producer", None,
    )
    assert len(calls) == 1


def test_commit_base_already_delivered_check_counts_existing_integration_branch(
    tmp_path, monkeypatch, capsys,
):
    from snodo.cli.commands import plan_delivery

    project, base = _repository(tmp_path)
    branch = "plan/commit-delivered/integration"
    _path, _commit = _branch(project, base, branch, "plan.txt")
    monkeypatch.setenv("SNODO_BASE_BRANCH", base)
    calls = []
    monkeypatch.setattr(
        plan_delivery, "_deliver_plan_integration",
        lambda *args, **kwargs: calls.append((args, kwargs)) or 0,
    )
    protocol = SimpleNamespace(
        delivery_for=lambda _mode: "local_merge",
        execution=SimpleNamespace(delivery_remote="origin"),
    )

    assert not plan_delivery.deliver_healthy_plan_wave(
        str(project), branch, "commit-delivered", {}, protocol, "producer", None,
    )
    output = capsys.readouterr().out
    assert "already delivered" in output
    assert "manual merge" in output
    assert calls == []


def test_plan_record_commit_lands_on_pinned_base_not_checked_out_branch(tmp_path, monkeypatch):
    from git import Repo
    from snodo.cli.commands.run_merge import _commit_plan_record
    from snodo.infrastructure.branch_move_journal import is_snodo_move

    project, base = _repository(tmp_path)
    with Repo(str(project)) as repo:
        repo.git.branch("release", base)
    plan_dir = project / ".snodo" / "plans" / "pinned-record"
    plan_dir.mkdir(parents=True)
    (plan_dir / "plan.yml").write_text("name: pinned-record\n")
    monkeypatch.setenv("SNODO_BASE_BRANCH", "release")

    _commit_plan_record(str(project), "pinned-record")

    with Repo(str(project)) as repo:
        assert repo.active_branch.name == "main"
        assert repo.commit("main").hexsha == base
        release_head = repo.commit("release").hexsha
        assert repo.commit("release").message.strip() == "chore: record plan pinned-record"
        assert "plan.yml" in repo.git.ls_tree("-r", "release", "--", ".snodo/plans/pinned-record")
    assert is_snodo_move(str(project), "release", release_head, since=0)


def test_plan_record_commit_skips_unrelated_checkout_with_commit_base(tmp_path, monkeypatch):
    from git import Repo
    from snodo.cli.commands.run_merge import _commit_plan_record

    project, base = _repository(tmp_path)
    plan_dir = project / ".snodo" / "plans" / "commit-record"
    plan_dir.mkdir(parents=True)
    (plan_dir / "plan.yml").write_text("name: commit-record\n")
    monkeypatch.setenv("SNODO_BASE_BRANCH", base)

    _commit_plan_record(str(project), "commit-record")

    with Repo(str(project)) as repo:
        assert repo.active_branch.name == "main"
        assert repo.head.commit.hexsha == base
        assert repo.head.commit.message.strip() == "base"


def test_unpinned_change_request_targets_default_base_branch(tmp_path, monkeypatch):
    from snodo.cli.commands.run_merge import _merge_on_success
    from snodo.core.interfaces import Task
    from snodo.infrastructure.audit import AuditLog
    from snodo.infrastructure.worktree import task_branch_name

    project, base = _repository(tmp_path, remote=True)
    task = Task(id="task_cr_default", spec="change request default base")
    branch = task_branch_name(task.id, task.spec)
    _path, commit = _branch(project, base, branch, "feature.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    _verification(audit, task.id, commit)
    calls = []

    class Provider:
        def create_change_request(self, source, title, body, target_branch=None):
            calls.append((source, target_branch))
            return "cr-2"

    monkeypatch.setattr("snodo.providers.registry.detect_provider", lambda *_: Provider())
    monkeypatch.delenv("SNODO_BASE_BRANCH", raising=False)

    result, preserve, value = _merge_on_success(
        str(project), task, 0, None, audit,
        delivery="change_request", remote="origin",
    )

    assert (result, preserve, value) == (0, False, (branch, "cr-2"))
    assert calls == [(branch, "main")]


def _plan_check_protocol(command, *, timeout=None):
    from snodo.compiler.models import Validator

    tooling = {"test_command": command}
    if timeout is not None:
        tooling["timeout"] = timeout
    quality = Validator(
        validator_id="qa-gate", validator_type="quality", tooling=tooling,
    )
    return SimpleNamespace(
        delivery_for=lambda _mode: "local_merge",
        execution=SimpleNamespace(delivery_remote="origin"),
        metadata={}, validators=[quality],
    )


@pytest.mark.parametrize(
    ("command", "timeout", "expected"),
    [
        (
            "echo plan-combined-output-line; exit 7",
            None,
            ["plan-combined-output-line", "exit code 7", "exit 7"],
        ),
        (
            "echo before-timeout-line; sleep 5",
            0.3,
            ["before-timeout-line", "time limit reached", "0.3s"],
        ),
        (
            "snodo-missing-test-command-xyz",
            None,
            ["snodo-missing-test-command-xyz", "command not found"],
        ),
    ],
    ids=["failing", "timeout", "not-found"],
)
def test_plan_delivery_refusal_prints_failed_combined_check(
    tmp_path, capsys, command, timeout, expected,
):
    from snodo.cli.commands.run_merge import _deliver_plan_integration
    from snodo.infrastructure.audit import AuditLog

    project, base = _repository(tmp_path)
    branch = "plan/check-detail/integration"
    integration, _commit = _branch(project, base, branch, "combined.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    protocol = _plan_check_protocol(command, timeout=timeout)

    result = _deliver_plan_integration(
        str(project), branch, "check-detail", "intent", protocol, "producer", audit,
        integration_path=integration,
    )

    assert result == 2
    error = capsys.readouterr().err
    refusal = "Refused merge for plan/check-detail/integration:"
    assert refusal in error
    assert error.index(refusal) < error.index("Combined-work check")
    assert command in error
    for text in expected:
        assert text in error
    if timeout is not None or "missing" in command:
        assert "not reach a verdict" in error
        assert "not a test failure" in error
        assert "Tests failed" not in error
        assert "failing test" not in error
    assert audit.get_history("unverified_merge_blocked")


def test_plan_delivery_passing_combined_check_prints_no_failure_detail(
    tmp_path, capsys,
):
    from snodo.cli.commands.run_merge import _deliver_plan_integration
    from snodo.infrastructure.audit import AuditLog

    project, base = _repository(tmp_path)
    branch = "plan/check-pass/integration"
    integration, _commit = _branch(project, base, branch, "combined.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    protocol = _plan_check_protocol("echo passing-plan-output")

    result = _deliver_plan_integration(
        str(project), branch, "check-pass", "intent", protocol, "producer", audit,
        integration_path=integration,
    )

    assert result == 0
    captured = capsys.readouterr()
    assert "Combined-work check" not in captured.err
    assert "Output (last lines kept by the check)" not in captured.err
    assert "✓ Merged plan/check-pass/integration" in captured.out


@pytest.mark.parametrize(
    ("command", "timeout", "expected"),
    [
        (
            "echo queue-combined-output-line; exit 9",
            None,
            ["queue-combined-output-line", "exit code 9", "exit 9"],
        ),
        (
            "echo queue-timeout-line; sleep 5",
            0.3,
            ["queue-timeout-line", "time limit reached", "0.3s"],
        ),
        (
            "snodo-missing-queue-command-xyz",
            None,
            ["snodo-missing-queue-command-xyz", "command not found"],
        ),
    ],
    ids=["failing", "timeout", "not-found"],
)
def test_queue_merge_refusal_prints_failed_combined_check(
    tmp_path, capsys, command, timeout, expected,
):
    from snodo.cli.commands.plan_delivery import verify_queue_merge_head
    from snodo.infrastructure.audit import AuditLog

    project, base = _repository(tmp_path)
    branch = "queue/default/integration"
    integration, _commit = _branch(project, base, branch, "queued.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    protocol = _plan_check_protocol(command, timeout=timeout)

    assert not verify_queue_merge_head(
        str(project), integration, "queue:default", protocol, audit, branch,
    )

    error = capsys.readouterr().err
    refusal = f"Refused queue merge for {branch}:"
    assert refusal in error
    assert error.index(refusal) < error.index("Combined-work check")
    assert command in error
    for text in expected:
        assert text in error
    if timeout is not None or "missing" in command:
        assert "not reach a verdict" in error
        assert "not a test failure" in error
        assert "Tests failed" not in error
        assert "failing test" not in error
    assert audit.get_history("unverified_merge_blocked")


def test_queue_merge_passing_combined_check_prints_no_failure_detail(
    tmp_path, capsys,
):
    from snodo.cli.commands.plan_delivery import verify_queue_merge_head
    from snodo.infrastructure.audit import AuditLog

    project, base = _repository(tmp_path)
    branch = "queue/pass/integration"
    integration, _commit = _branch(project, base, branch, "queued.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    protocol = _plan_check_protocol("echo passing-queue-output")

    assert verify_queue_merge_head(
        str(project), integration, "queue:pass", protocol, audit, branch,
    )

    error = capsys.readouterr().err
    assert "Combined-work check" not in error
    assert "Output (last lines kept by the check)" not in error
    assert not audit.get_history("unverified_merge_blocked")
