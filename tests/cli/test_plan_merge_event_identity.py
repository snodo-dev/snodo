"""Plan deliveries and task merges keep distinct audit event identities."""

from types import SimpleNamespace

from git import Repo


def _repository(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    repo = Repo.init(project, initial_branch="main")
    repo.config_writer().set_value("user", "name", "Snodo Test").release()
    repo.config_writer().set_value("user", "email", "snodo@example.invalid").release()
    (project / "base.txt").write_text("base\n")
    repo.index.add(["base.txt"])
    base = repo.index.commit("base").hexsha
    repo.close()
    return project, base


def _branch(project, base, branch, filename):
    path = project / f"checkout-{filename}"
    with Repo(str(project)) as repo:
        repo.git.worktree("add", "-b", branch, str(path), base)
    with Repo(str(path)) as worktree:
        (path / filename).write_text("change\n")
        worktree.index.add([filename])
        commit = worktree.index.commit(f"add {filename}").hexsha
    return path, commit


def _protocol(delivery="local_merge"):
    return SimpleNamespace(
        delivery_for=lambda _mode: delivery,
        execution=SimpleNamespace(delivery_remote="origin"),
        metadata={},
        validators=[],
    )


def test_plan_delivery_event_names_plan_without_wave_or_target_change(tmp_path, monkeypatch):
    from snodo.cli.commands.run_merge import _deliver_plan_integration
    from snodo.infrastructure.audit import AuditLog

    project, base = _repository(tmp_path)
    plan_name = "named-delivery"
    branch = f"plan/{plan_name}/integration"
    _branch(project, base, branch, "plan.txt")
    wrong_target = "plan/wrong/integration"
    _wrong_path, wrong_commit = _branch(project, base, wrong_target, "wrong.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    monkeypatch.setenv("SNODO_PLAN_INTEGRATION_BRANCH", wrong_target)

    result = _deliver_plan_integration(
        str(project), branch, plan_name, "deliver content", _protocol(),
        "producer", audit, integration_path=project,
    )

    assert result == 0
    events = audit.get_history("task_merged")
    assert len(events) == 1
    data = events[0].data
    assert data["task_ref"] == plan_name
    assert data["plan_name"] == plan_name
    assert data.get("plan_wave") is None
    assert "plan_wave" not in data
    with Repo(str(project)) as repo:
        assert "plan.txt" in repo.git.ls_tree("-r", "main")
        assert repo.commit(wrong_target).hexsha == wrong_commit


def test_task_merge_event_keeps_plan_name_and_wave(tmp_path, monkeypatch):
    from snodo.cli.commands.run_merge import _merge_on_success
    from snodo.core.interfaces import Task
    from snodo.infrastructure.audit import AuditLog
    from snodo.infrastructure.worktree import task_branch_name

    project, base = _repository(tmp_path)
    plan_name = "task-plan"
    task_id = "1.1_task"
    plan_dir = project / ".snodo" / "plans" / plan_name
    plan_dir.mkdir(parents=True)
    (plan_dir / "plan.yml").write_text(
        f"name: {plan_name}\nwaves:\n  - id: wave_1\n    tasks:\n      - {task_id}\n"
    )
    integration_branch = f"plan/{plan_name}/integration"
    _branch(project, base, integration_branch, "integration.txt")
    task = Task(id=task_id, spec="add task content")
    branch = task_branch_name(task.id, task.spec, plan_name)
    _branch(project, base, branch, "task.txt")
    audit = AuditLog(str(tmp_path / "audit.log"))
    monkeypatch.setenv("SNODO_PLAN_INTEGRATION_BRANCH", integration_branch)

    result = _merge_on_success(
        str(project), task, 0, None, audit,
        plan_name=plan_name, protocol=_protocol(),
    )

    assert result[0] == 0
    events = audit.get_history("task_merged")
    assert len(events) == 1
    data = events[0].data
    assert data["task_ref"] == task_id
    assert data["plan_name"] == plan_name
    assert data["plan_wave"] == "wave_1"
