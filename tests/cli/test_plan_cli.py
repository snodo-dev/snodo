"""Tests for the plan CLI authoring/execution subcommands (Fixes #130).

Covers: plan run, plan add-task, plan add-wave, plan delete — each happy path,
each refusal path, and that plan run reaches _run_plan with the same args
`snodo run --plan` produces.
"""

import re
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import yaml

from snodo.cli.commands.plan_cmd import _plan_list, plan_command
from snodo.mcp.status import STATUS_MARKERS, TASK_STATUSES, status_marker


@pytest.fixture
def plan_env(tmp_path, monkeypatch):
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
modules:
  - module_id: "core"
    paths: ["src/core"]
    tooling:
      test_command: "pytest tests/core"
disagreement_policy: "unanimous"
""".strip()
    (snodo_dir / "protocol.yml").write_text(protocol_content)

    monkeypatch.chdir(project_dir)
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: str(project_dir))
    return project_dir


def _create_plan(project_dir, name="p1"):
    """Create a plan via the planner (empty waves)."""
    from snodo.mcp.planner import PlannerMCP
    planner = PlannerMCP(str(project_dir))
    return planner.decompose("Test plan", name)


def _planner(project_dir):
    from snodo.mcp.planner import PlannerMCP
    return PlannerMCP(str(project_dir))


def test_plan_list_is_newest_first_and_reports_derived_status(plan_env, capsys):
    """The concise listing puts the recently active plan at the top."""
    import os
    import time

    planner = _planner(plan_env)
    _create_plan(plan_env, "older")
    _create_plan(plan_env, "newer")
    planner.generate_spec("older", "1.1_old", "spec")
    planner.generate_spec("newer", "1.1_new", "spec")
    planner.update_status("older", "1.1_old", "completed")
    planner.update_status("newer", "1.1_new", "blocked")
    now = time.time()
    os.utime(planner.plans_dir / "older" / "status.json", (now - 20, now - 20))
    os.utime(planner.plans_dir / "newer" / "status.json", (now, now))

    assert _plan_list(planner) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines.index(next(line for line in lines if "newer" in line)) < lines.index(
        next(line for line in lines if "older" in line)
    )
    assert "blocked" in next(line for line in lines if "newer" in line)
    assert "1/1" in next(line for line in lines if "older" in line)


def test_plan_list_json_contains_same_facts_without_paging(plan_env, capsys):
    """JSON exposes the table facts and never invokes the pager."""
    import json
    from unittest.mock import patch

    planner = _planner(plan_env)
    _create_plan(plan_env, "p1")
    planner.generate_spec("p1", "1.1_task", "spec")
    planner.update_status("p1", "1.1_task", "in_progress")
    with patch("rich.console.Console.pager", side_effect=AssertionError("paged JSON")):
        assert _plan_list(planner, SimpleNamespace(json=True)) == 0
    payload = json.loads(capsys.readouterr().out)
    item = payload["plans"][0]
    assert item["name"] == "p1"
    assert item["progress"] == {"completed": 0, "total": 1}
    assert item["status"] == "in_progress"


def _set_intent_ref(project_dir, name, intent_ref=None):
    plan_file = project_dir / ".snodo" / "plans" / name / "plan.yml"
    data = yaml.safe_load(plan_file.read_text())
    if intent_ref is not None:
        data["intent_ref"] = intent_ref
    plan_file.write_text(yaml.safe_dump(data))


def test_plan_list_intent_ref_is_optional_in_text_and_json(plan_env, capsys):
    import json

    planner = _planner(plan_env)
    _create_plan(plan_env, "with_ref")
    _create_plan(plan_env, "without_ref")
    planner.generate_spec("with_ref", "1.1_task", "spec")
    planner.generate_spec("without_ref", "1.1_task", "spec")
    from snodo.infrastructure.intent_store import IntentStore
    intent_ref = IntentStore(plan_env).record("Build the plan")["id"]
    _set_intent_ref(plan_env, "with_ref", intent_ref)
    assert planner.get_plan("with_ref").intent_ref == intent_ref

    assert _plan_list(planner) == 0
    text = capsys.readouterr().out
    assert f"Intent ref: with_ref = {intent_ref}" in text

    assert _plan_list(planner, SimpleNamespace(json=True)) == 0
    plans = json.loads(capsys.readouterr().out)["plans"]
    with_ref = next(item for item in plans if item["name"] == "with_ref")
    without_ref = next(item for item in plans if item["name"] == "without_ref")
    assert with_ref["intent_ref"] == intent_ref
    assert "intent_ref" not in without_ref


def test_plan_status_prints_optional_intent_ref(plan_env, capsys):
    _create_plan(plan_env, "with_ref")
    _planner(plan_env).generate_spec("with_ref", "1.1_task", "spec")
    from snodo.infrastructure.intent_store import IntentStore
    intent_ref = IntentStore(plan_env).record("Build the plan")["id"]
    _set_intent_ref(plan_env, "with_ref", intent_ref)
    assert plan_command(SimpleNamespace(plan_action="status", name="with_ref")) == 0
    output = capsys.readouterr().out
    assert output.index("Intent:") < output.index(f"Intent ref: {intent_ref}")

    _create_plan(plan_env, "without_ref")
    _planner(plan_env).generate_spec("without_ref", "1.1_task", "spec")
    assert plan_command(SimpleNamespace(plan_action="status", name="without_ref")) == 0
    output = capsys.readouterr().out
    assert "Intent ref:" not in output


def test_plan_list_includes_task_without_plan(plan_env, capsys):
    """A manually run task remains visible outside the plan hierarchy."""
    import json

    planner = _planner(plan_env)
    _create_plan(plan_env, "p1")
    task_dir = plan_env / ".snodo" / "tasks" / "manual_task"
    task_dir.mkdir(parents=True)
    (task_dir / "state.json").write_text(json.dumps({"status": "errored"}))

    assert _plan_list(planner, SimpleNamespace(tree=True)) == 0
    assert "(unassigned) manual_task: errored" in capsys.readouterr().out


def test_plan_list_formats_unassigned_epoch_timestamp(plan_env, capsys):
    """Standalone task epoch timestamps render in the table without crashing."""
    import json

    planner = _planner(plan_env)
    task_dir = plan_env / ".snodo" / "tasks" / "manual_task"
    task_dir.mkdir(parents=True)
    (task_dir / "state.json").write_text(json.dumps({"status": "running", "started_at": 1.5}))

    assert _plan_list(planner) == 0
    output = capsys.readouterr().out
    assert "manual_task" in output
    assert "1970-01-01" in output
    assert "ago" in output


def test_plan_list_excerpts_summary_and_precedes_status_hint(plan_env, capsys):
    """The table keeps long intent text compact and explains how to inspect it."""
    planner = _planner(plan_env)
    planner.decompose("A" * 120, "p1")

    assert _plan_list(planner) == 0
    output = capsys.readouterr().out
    assert "A" * 120 not in output
    assert "A" * 10 in output
    assert "…" in output
    assert output.index("Inspect a plan with: snodo plan status <name>") < output.index("Plans")


def test_plan_list_pages_tty_output_but_not_piped_output(plan_env, monkeypatch):
    """Interactive output uses the pager; redirected output remains a stream."""
    from contextlib import nullcontext
    from rich.console import Console
    from unittest.mock import patch

    planner = _planner(plan_env)
    for index in range(25):
        _create_plan(plan_env, f"p{index:02d}")
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    with patch.object(Console, "pager", return_value=nullcontext()) as pager:
        assert _plan_list(planner) == 0
        assert pager.call_count == 1
    monkeypatch.setattr("sys.stdout.isatty", lambda: False)
    with patch.object(Console, "pager", side_effect=AssertionError("piped output paged")):
        assert _plan_list(planner) == 0


# ============================================================================
# plan run
# ============================================================================

def test_plan_run_args_carries_all_run_command_parameters(plan_env):
    """plan_run produces a RunArgs instance carrying every parameter derived from `snodo run`."""
    import inspect
    import typer
    from snodo.cli.commands.run_cmd import register
    from snodo.cli.commands.plan_cmd import plan_run

    app = typer.Typer()
    register(app)

    run_cmd_info = next(cmd for cmd in app.registered_commands if (cmd.name or cmd.callback.__name__) == "run")
    run_params = set(inspect.signature(run_cmd_info.callback).parameters.keys())

    captured = {}

    def fake_run_plan(args):
        captured["args"] = args
        return 0

    with patch("snodo.cli.commands.plan_run._run_plan", side_effect=fake_run_plan):
        plan_run("p1", wave=1, interactive=False, protocol=".snodo/protocol.yml", model=None)

    produced_args = captured["args"]
    for param_name in run_params:
        assert hasattr(produced_args, param_name), (
            f"RunArgs object produced by plan_run is missing parameter '{param_name}' defined on the run command"
        )


def test_plan_run_end_to_end_with_mock_coder(tmp_path, monkeypatch):
    """snodo plan run executes a plan end-to-end through real _run_plan with --mock without AttributeError."""
    import json
    import subprocess
    from snodo.mcp.planner import PlannerMCP
    from snodo.cli.commands.run_cmd import RunArgs
    from snodo.cli.commands.plan_run import _run_plan

    project_dir = tmp_path / "project"
    project_dir.mkdir()
    subprocess.run(["git", "init"], cwd=str(project_dir), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=str(project_dir), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(project_dir), capture_output=True, check=True)
    readme = project_dir / "README.md"
    readme.write_text("test")
    subprocess.run(["git", "add", "."], cwd=str(project_dir), capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(project_dir), capture_output=True, check=True)

    snodo_dir = project_dir / ".snodo"
    snodo_dir.mkdir()

    protocol_content = """
protocol_id: "test_plan_e2e"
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
      test_command: "echo test passed"
    criteria: ["Pass quality"]
disagreement_policy: "unanimous"
""".strip()
    (snodo_dir / "protocol.yml").write_text(protocol_content)

    monkeypatch.chdir(project_dir)
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: str(project_dir))

    planner = PlannerMCP(str(project_dir))
    planner.decompose("Build test task", "e2e_plan")

    spec_dir = snodo_dir / "plans" / "e2e_plan" / "wave_1"
    spec_dir.mkdir(parents=True, exist_ok=True)
    spec_file = spec_dir / "1.1_test_task.md"
    spec_file.write_text("INTENT: Test task intent.\nCONSTRAINTS: Do not break tests.")

    plan_file = snodo_dir / "plans" / "e2e_plan" / "plan.yml"
    plan_data = yaml.safe_load(plan_file.read_text())
    plan_data["waves"] = [{"id": 1, "tasks": ["1.1_test"]}]
    plan_file.write_text(yaml.dump(plan_data))

    status_file = snodo_dir / "plans" / "e2e_plan" / "status.json"
    status_data = {"version": "1.0", "tasks": {"1.1_test": "pending"}}
    status_file.write_text(json.dumps(status_data))

    subprocess.run(["git", "add", "."], cwd=str(project_dir), capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "add plan and spec"], cwd=str(project_dir), capture_output=True, check=True)

    args = RunArgs(
        plan="e2e_plan",
        mock=True,
        no_isolation=True,
    )

    # Keep this focused on run-context wiring: exercise the real inline task
    # graph, while replacing the merge operation with a successful audited
    # merge so task_merged is observable without an unrelated Git verification.
    def audited_merge(_project_root, task, _result, session_id, audit_log, **_kwargs):
        audit_log.append_event("task_merged", {
            "op": "task_merged", "task_ref": task.id, "session_id": session_id,
        })
        return 0, False, "test-branch"

    monkeypatch.setattr("snodo.cli.commands.run_cmd._should_auto_merge", lambda *a, **k: True)
    monkeypatch.setattr("snodo.cli.commands.run_cmd._merge_on_success", audited_merge)

    res = _run_plan(args)
    assert res == 0

    from snodo.infrastructure.audit import get_audit_log
    events = get_audit_log().get_history()
    task_events = {
        event.event_type
        for event in events
        if event.data.get("task_ref") == "1.1_test"
    }
    assert {"validate", "dispatch", "task_merged"} <= task_events


# ============================================================================
# plan add-task
# ============================================================================

def test_plan_add_task_happy_path(plan_env, capsys):
    """add-task reads the spec file and calls planner.generate_spec."""
    _create_plan(plan_env, "p1")
    spec_file = plan_env / "spec.md"
    spec_file.write_text("Build the models module")

    result = plan_command(SimpleNamespace(
        plan_action="add-task", plan="p1", task_id="1.1_models",
        spec_file=str(spec_file), parent=None, replace=False,
    ))

    assert result == 0
    out = capsys.readouterr().out
    assert "Task 1.1_models added to plan p1" in out

    planner = _planner(plan_env)
    plan = planner.get_plan("p1")
    assert "1.1_models" in [t for w in plan.waves for t in w.tasks]
    spec = (plan_env / ".snodo" / "plans" / "p1" / "wave_1" / "1.1_models_task.md").read_text()
    assert spec == "Build the models module"


def test_plan_add_task_stores_declared_module(plan_env, capsys):
    _create_plan(plan_env, "scoped")
    spec_file = plan_env / "spec.md"
    spec_file.write_text("Change core")

    result = plan_command(SimpleNamespace(
        plan_action="add-task", plan="scoped", task_id="1.1_core",
        spec_file=str(spec_file), parent=None, replace=False, module="core",
    ))

    assert result == 0
    entry = _planner(plan_env).get_status("scoped")["tasks"]["1.1_core"]
    assert entry["module_id"] == "core"


def test_plan_add_task_rejects_unknown_module(plan_env, capsys):
    _create_plan(plan_env, "scoped")
    spec_file = plan_env / "spec.md"
    spec_file.write_text("Change core")

    result = plan_command(SimpleNamespace(
        plan_action="add-task", plan="scoped", task_id="1.1_core",
        spec_file=str(spec_file), parent=None, replace=False, module="missing",
    ))

    assert result == 1
    assert "Declared modules: core" in capsys.readouterr().err


def test_plan_add_task_rejects_bad_task_id(plan_env, capsys):
    """add-task rejects a task id that is not <wave>.<seq>_<name>."""
    _create_plan(plan_env, "p1")
    spec_file = plan_env / "spec.md"
    spec_file.write_text("spec")

    result = plan_command(SimpleNamespace(
        plan_action="add-task", plan="p1", task_id="models",
        spec_file=str(spec_file), parent=None, replace=False,
    ))

    assert result == 1
    err = capsys.readouterr().err
    assert "invalid task id 'models'" in err
    assert "1.1_models" in err


def test_plan_add_task_missing_spec_file_is_error(plan_env, capsys):
    """add-task with a missing spec file is an error, not an empty spec."""
    _create_plan(plan_env, "p1")

    result = plan_command(SimpleNamespace(
        plan_action="add-task", plan="p1", task_id="1.1_models",
        spec_file=str(plan_env / "nope.md"), parent=None, replace=False,
    ))

    assert result == 1
    err = capsys.readouterr().err
    assert "spec file not found" in err


def test_plan_add_task_duplicate_refused_without_replace(plan_env, capsys):
    """add-task refuses a duplicate task id unless --replace."""
    _create_plan(plan_env, "p1")
    spec_file = plan_env / "spec.md"
    spec_file.write_text("spec")

    args = SimpleNamespace(
        plan_action="add-task", plan="p1", task_id="1.1_models",
        spec_file=str(spec_file), parent=None, replace=False,
    )
    assert plan_command(args) == 0

    result = plan_command(args)
    assert result == 1
    err = capsys.readouterr().err
    assert "already exists" in err


def test_plan_add_task_replace_overwrites(plan_env, capsys):
    """add-task --replace overwrites an existing task spec."""
    _create_plan(plan_env, "p1")
    spec_file = plan_env / "spec.md"
    spec_file.write_text("v1")

    args = SimpleNamespace(
        plan_action="add-task", plan="p1", task_id="1.1_models",
        spec_file=str(spec_file), parent=None, replace=False,
    )
    assert plan_command(args) == 0

    spec_file.write_text("v2")
    args.replace = True
    result = plan_command(args)
    assert result == 0

    spec = (plan_env / ".snodo" / "plans" / "p1" / "wave_1" / "1.1_models_task.md").read_text()
    assert spec == "v2"


def test_plan_add_task_reports_invalid_plan(plan_env, capsys):
    """add-task reports when the plan no longer verifies."""
    _create_plan(plan_env, "p1")
    spec_file = plan_env / "spec.md"
    spec_file.write_text("spec")

    # Adding a task to wave 3 when only wave 1 exists creates a wave-number
    # gap, so the plan no longer verifies — add-task must report it.
    result = plan_command(SimpleNamespace(
        plan_action="add-task", plan="p1", task_id="3.1_models",
        spec_file=str(spec_file), parent=None, replace=False,
    ))

    assert result == 1
    err = capsys.readouterr().err
    assert "plan is now invalid" in err


# ============================================================================
# plan add-wave
# ============================================================================

def test_plan_add_wave_happy_path(plan_env, capsys):
    """add-wave adds a wave to plan.yml.

    `plan create` scaffolds wave 1, so the first wave a caller adds is 2.
    """
    _create_plan(plan_env, "p1")

    result = plan_command(SimpleNamespace(
        plan_action="add-wave", plan="p1", id="2", depends_on=None,
    ))

    assert result == 0
    out = capsys.readouterr().out
    assert "Wave 2 added to plan p1" in out

    plan_file = plan_env / ".snodo" / "plans" / "p1" / "plan.yml"
    data = yaml.safe_load(plan_file.read_text())
    assert [w["id"] for w in data["waves"]] == [1, 2]


def test_plan_add_wave_with_dependency(plan_env, capsys):
    """add-wave --depends-on 1,2 records dependencies."""
    _create_plan(plan_env, "p1")  # scaffolds wave 1
    assert plan_command(SimpleNamespace(
        plan_action="add-wave", plan="p1", id="2", depends_on=None)) == 0

    result = plan_command(SimpleNamespace(
        plan_action="add-wave", plan="p1", id="3", depends_on="1,2",
    ))

    assert result == 0
    plan_file = plan_env / ".snodo" / "plans" / "p1" / "plan.yml"
    data = yaml.safe_load(plan_file.read_text())
    w3 = next(w for w in data["waves"] if w["id"] == 3)
    assert w3["depends_on"] == [1, 2]


def test_plan_add_wave_refuses_non_integer_id(plan_env, capsys):
    """add-wave refuses a non-integer wave id by name."""
    _create_plan(plan_env, "p1")

    result = plan_command(SimpleNamespace(
        plan_action="add-wave", plan="p1", id="abc", depends_on=None,
    ))

    assert result == 1
    err = capsys.readouterr().err
    assert "wave id 'abc' is not an integer" in err


def test_plan_add_wave_existing_is_idempotent(plan_env, capsys):
    """Adding wave 1 after `plan create` (which scaffolds wave 1) is the natural
    next command and must not error — it is an idempotent no-op (Fixes #192)."""
    _create_plan(plan_env, "p1")  # scaffolds wave 1

    result = plan_command(SimpleNamespace(
        plan_action="add-wave", plan="p1", id="1", depends_on=None,
    ))

    assert result == 0
    out = capsys.readouterr().out
    assert "already exists" in out

    plan_file = plan_env / ".snodo" / "plans" / "p1" / "plan.yml"
    data = yaml.safe_load(plan_file.read_text())
    # The wave was not duplicated.
    assert [w["id"] for w in data["waves"]] == [1]


def test_plan_add_wave_existing_updates_dependencies(plan_env, capsys):
    """add-wave on an existing wave with --depends-on updates its dependencies
    rather than erroring."""
    _create_plan(plan_env, "p1")  # scaffolds wave 1
    assert plan_command(SimpleNamespace(
        plan_action="add-wave", plan="p1", id="2", depends_on=None)) == 0

    result = plan_command(SimpleNamespace(
        plan_action="add-wave", plan="p1", id="1", depends_on="2",
    ))
    assert result == 0

    plan_file = plan_env / ".snodo" / "plans" / "p1" / "plan.yml"
    data = yaml.safe_load(plan_file.read_text())
    w1 = next(w for w in data["waves"] if w["id"] == 1)
    assert w1["depends_on"] == [2]


def test_plan_add_wave_refuses_unknown_dependency(plan_env, capsys):
    """add-wave refuses a dependency on a wave that does not exist."""
    _create_plan(plan_env, "p1")

    result = plan_command(SimpleNamespace(
        plan_action="add-wave", plan="p1", id="2", depends_on="9",
    ))

    assert result == 1
    err = capsys.readouterr().err
    assert "depends on wave 9, which does not exist" in err


# ============================================================================
# plan delete
# ============================================================================

def test_plan_delete_happy_path(plan_env, capsys):
    """delete removes the plan directory."""
    _create_plan(plan_env, "p1")

    result = plan_command(SimpleNamespace(plan_action="delete", name="p1", force=False))

    assert result == 0
    out = capsys.readouterr().out
    assert "Plan 'p1' deleted." in out
    assert not (plan_env / ".snodo" / "plans" / "p1").exists()


def test_plan_delete_refuses_active_tasks(plan_env, capsys):
    """delete without --force refuses when a task is completed or in_progress."""
    _create_plan(plan_env, "p1")
    planner = _planner(plan_env)
    spec_file = plan_env / "spec.md"
    spec_file.write_text("spec")
    planner.generate_spec("p1", "1.1_models", "spec")
    planner.update_status("p1", "1.1_models", "completed")

    result = plan_command(SimpleNamespace(plan_action="delete", name="p1", force=False))

    assert result == 1
    err = capsys.readouterr().err
    assert "refusing to delete plan with active tasks" in err
    assert "1.1_models" in err
    assert (plan_env / ".snodo" / "plans" / "p1").exists()


def test_plan_delete_force_overrides_active_tasks(plan_env, capsys):
    """delete --force removes a plan even with active tasks."""
    _create_plan(plan_env, "p1")
    planner = _planner(plan_env)
    spec_file = plan_env / "spec.md"
    spec_file.write_text("spec")
    planner.generate_spec("p1", "1.1_models", "spec")
    planner.update_status("p1", "1.1_models", "in_progress")

    result = plan_command(SimpleNamespace(plan_action="delete", name="p1", force=True))

    assert result == 0
    assert not (plan_env / ".snodo" / "plans" / "p1").exists()


def test_plan_delete_missing_plan(plan_env, capsys):
    """delete of a nonexistent plan is an error."""
    result = plan_command(SimpleNamespace(plan_action="delete", name="nope", force=False))

    assert result == 1
    err = capsys.readouterr().err
    assert "plan not found: nope" in err


# ============================================================================
# plan status — reachable thread from a blocked row
# ============================================================================

def _write_job(project_dir, job_id, task_json, state_json):
    job_dir = project_dir / ".snodo" / "jobs" / job_id
    job_dir.mkdir(parents=True)
    import json
    (job_dir / "task.json").write_text(json.dumps(task_json))
    (job_dir / "state.json").write_text(json.dumps(state_json))
    return job_dir


def test_plan_status_blocked_row_carries_the_command_that_reaches_its_logs(plan_env, capsys):
    """A blocked row names the real child job id, so one copied command reaches
    that task's logs (Fixes #279)."""
    _create_plan(plan_env, "p_watch")
    planner = _planner(plan_env)
    planner.generate_spec("p_watch", "1.1_gate", "spec")
    planner.generate_spec("p_watch", "1.2_models", "spec")
    planner.update_status("p_watch", "1.1_gate", "blocked")
    planner.update_status("p_watch", "1.2_models", "completed")

    _write_job(
        plan_env, "j_planrun",
        {"plan_name": "p_watch"},
        {"status": "running", "job_type": "plan", "created_at": 900},
    )
    _write_job(
        plan_env, "j_childgate",
        {"task_id": "1.1_gate", "parent_job": "j_planrun"},
        {"status": "blocked", "created_at": 901},
    )
    # A completed child that never needs a look must not grow an id column.
    _write_job(
        plan_env, "j_childmodels",
        {"task_id": "1.2_models", "parent_job": "j_planrun"},
        {"status": "completed", "created_at": 902},
    )

    result = plan_command(SimpleNamespace(plan_action="status", name="p_watch"))

    assert result == 0
    out = capsys.readouterr().out
    blocked_line = next(
        line for line in out.splitlines() if "1.1_gate" in line
    )
    assert "snodo logs j_childgate" in blocked_line
    # The healthy row carries no id.
    completed_line = next(
        line for line in out.splitlines() if "1.2_models" in line
    )
    assert "j_childmodels" not in completed_line
    # Following the plan is one command that already exists.
    assert "snodo logs j_planrun --watch" in out


def test_plan_status_run_summary_human_and_json(plan_env, capsys):
    import json
    from typer.testing import CliRunner
    from snodo.cli.commands.plan_cmd import app

    _create_plan(plan_env, "p_summary")
    planner = _planner(plan_env)
    planner.generate_spec("p_summary", "1.1_ok", "spec")
    planner.generate_spec("p_summary", "1.2_halt", "spec")
    _write_job(plan_env, "j_summary", {"plan_name": "p_summary"}, {"status": "completed", "job_type": "plan"})
    _write_job(plan_env, "j_ok", {"task_id": "1.1_ok", "parent_job": "j_summary"}, {"status": "completed", "cost": {"cost_usd": 0.25}, "usage": [{"total_tokens": 120}], "duration_seconds": 4, "delivered_branch": "main"})
    _write_job(plan_env, "j_halt", {"task_id": "1.2_halt", "parent_job": "j_summary"}, {"status": "blocked", "halt": {"halt_type": "validator_block", "final_decision": "blocked", "attempts": {"total": 2}}, "duration_seconds": 8})

    runner = CliRunner()
    human = runner.invoke(app, ["status", "p_summary", "--run-summary"])
    assert human.exit_code == 0, human.output
    assert "1.1_ok: outcome=completed" in human.output
    assert "cost=$0.2500" in human.output and "delivered=yes" in human.output
    assert "1.2_halt: outcome=blocked" in human.output and "cost=unknown" in human.output
    assert "Totals: tasks=2, attempts=2, tokens=120" in human.output

    machine = runner.invoke(app, ["status", "p_summary", "--run-summary", "--json"])
    assert machine.exit_code == 0, machine.output
    payload = json.loads(machine.output)
    assert payload["run_job_id"] == "j_summary"
    assert payload["task_count"] == 2
    assert payload["tasks"][0]["cost_usd"] == 0.25
    assert payload["tasks"][1]["halt_type"] == "validator_block"
    assert payload["tasks"][1]["cost_usd"] is None
    assert payload["totals"]["unknown_cost_runs"] == 1

    default = runner.invoke(app, ["status", "p_summary"])
    assert default.exit_code == 0
    assert "Totals: tasks=" not in default.output


def test_plan_and_logs_views_share_engine_status_markers(plan_env, capsys):
    """Every engine task status has the same marker in both plan views."""
    _create_plan(plan_env, "marker_plan")
    planner = _planner(plan_env)
    task_ids = {}
    for index, status in enumerate(sorted(TASK_STATUSES), start=1):
        task_id = f"1.{index}_{status}"
        planner.generate_spec("marker_plan", task_id, "spec")
        planner.update_status("marker_plan", task_id, status)
        task_ids[status] = task_id

    _write_job(
        plan_env,
        "j_marker_plan",
        {"plan_name": "marker_plan"},
        {"status": "completed", "job_type": "plan"},
    )
    job_dir = plan_env / ".snodo" / "jobs" / "j_marker_plan"
    (job_dir / "stdout.log").write_text("")

    assert set(STATUS_MARKERS) == TASK_STATUSES

    assert plan_command(SimpleNamespace(plan_action="status", name="marker_plan")) == 0
    plan_output = capsys.readouterr().out

    from snodo.cli.commands.logs_cmd import logs_command

    assert logs_command(SimpleNamespace(composite_id="j_marker_plan", watch=False)) == 0
    logs_output = capsys.readouterr().out

    for status, task_id in task_ids.items():
        marker = f"[{status_marker(status)}] {task_id}: {status}"
        assert marker in plan_output
        assert marker in logs_output


# ============================================================================
# --base-branch launch pin
# ============================================================================

def _base_plan_repo(tmp_path, base_branch=None):
    import subprocess
    from pathlib import Path

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("init\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)
    subprocess.run(["git", "branch", "release"], cwd=repo, check=True)
    subprocess.run(["git", "branch", "feature"], cwd=repo, check=True)
    snodo_dir = repo / ".snodo"
    snodo_dir.mkdir()
    content = (
        'protocol_id: "test_plan_base"\n'
        'name: "Test Plan Base"\n'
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
    )
    if base_branch:
        content += f'execution:\n  base_branch: "{base_branch}"\n'
    (snodo_dir / "protocol.yml").write_text(content)
    return Path(repo)


@pytest.mark.parametrize(
    ("protocol_base", "option", "expected"),
    [
        (None, None, "main"),
        ("release", None, "release"),
        ("release", "feature", "feature"),
    ],
)
def test_plan_run_base_branch_precedence(
    tmp_path, monkeypatch, capsys, protocol_base, option, expected,
):
    import os
    from snodo.cli.commands import plan_cmd
    from snodo.tools.git import BASE_BRANCH_ENV

    repo = _base_plan_repo(tmp_path, base_branch=protocol_base)
    monkeypatch.setenv(BASE_BRANCH_ENV, "")
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: str(repo))
    seen = []

    def fake_run_plan(args):
        seen.append(os.environ.get(BASE_BRANCH_ENV))
        return 0

    monkeypatch.setattr("snodo.cli.commands.plan_run._run_plan", fake_run_plan)

    result = plan_cmd.plan_run(
        "p1", protocol=".snodo/protocol.yml", base_branch=option, mock=True,
    )
    assert result == 0
    assert seen == [expected]
    assert f"Base branch pinned: {expected}" in capsys.readouterr().out


def test_plan_run_current_is_resolved_once_and_fixed_when_checkout_changes(tmp_path, monkeypatch):
    import os
    import subprocess
    from snodo.cli.commands import plan_cmd
    from snodo.tools.git import BASE_BRANCH_ENV, resolve_base_branch

    repo = _base_plan_repo(tmp_path)
    subprocess.run(["git", "checkout", "-q", "feature"], cwd=repo, check=True)
    monkeypatch.setenv(BASE_BRANCH_ENV, "")
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: str(repo))
    observed = []

    def fake_run_plan(args):
        observed.append(os.environ.get(BASE_BRANCH_ENV))
        subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
        observed.append(os.environ.get(BASE_BRANCH_ENV))
        observed.append(resolve_base_branch(str(repo)))
        return 0

    monkeypatch.setattr("snodo.cli.commands.plan_run._run_plan", fake_run_plan)

    result = plan_cmd.plan_run(
        "p1", protocol=".snodo/protocol.yml", base_branch="current", mock=True,
    )
    assert result == 0
    assert observed == ["feature", "feature", "feature"]


def test_plan_run_commit_sha_is_pinned(tmp_path, monkeypatch):
    import os
    import subprocess
    from snodo.cli.commands import plan_cmd
    from snodo.tools.git import BASE_BRANCH_ENV

    repo = _base_plan_repo(tmp_path)
    subprocess.run(["git", "checkout", "-q", "feature"], cwd=repo, check=True)
    (repo / "second.txt").write_text("second\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "second"], cwd=repo, check=True)
    first = subprocess.run(
        ["git", "rev-parse", "HEAD~1"], cwd=repo, capture_output=True, text=True, check=True,
    ).stdout.strip()
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
    monkeypatch.setenv(BASE_BRANCH_ENV, "")
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: str(repo))
    seen = []
    monkeypatch.setattr(
        "snodo.cli.commands.plan_run._run_plan",
        lambda args: seen.append(os.environ.get(BASE_BRANCH_ENV)) or 0,
    )

    result = plan_cmd.plan_run(
        "p1", protocol=".snodo/protocol.yml", base_branch=first[:7], mock=True,
    )
    assert result == 0
    assert seen == [first]


def test_plan_run_unknown_base_fails_before_any_worktree(tmp_path, monkeypatch, capsys):
    from snodo.cli.commands import plan_cmd
    from snodo.tools.git import BASE_BRANCH_ENV

    repo = _base_plan_repo(tmp_path)
    monkeypatch.setenv(BASE_BRANCH_ENV, "")
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: str(repo))
    called = []
    monkeypatch.setattr(
        "snodo.cli.commands.plan_run._run_plan",
        lambda args: called.append(args) or 0,
    )

    result = plan_cmd.plan_run(
        "p1", protocol=".snodo/protocol.yml", base_branch="does-not-exist", mock=True,
    )
    assert result == 1
    assert called == []
    assert not (tmp_path / ".snodo-worktrees").exists()
    assert "Unknown base 'does-not-exist'" in capsys.readouterr().err


def test_plan_run_command_accepts_base_branch_option(monkeypatch):
    from typer.testing import CliRunner
    from snodo.cli.commands import plan_cmd

    received = []
    monkeypatch.setattr(plan_cmd, "_plan_run", lambda args: received.append(args) or 0)

    result = CliRunner().invoke(plan_cmd.app, ["run", "example", "--base-branch", "current"])
    assert result.exit_code == 0, result.output
    assert len(received) == 1
    assert received[0].base_branch == "current"
    help_output = CliRunner().invoke(plan_cmd.app, ["run", "--help"]).output
    # Typer forces colour under GITHUB_ACTIONS, which splits flags with escape codes.
    assert "--base-branch" in re.sub(r"\x1b\[[0-9;]*m", "", help_output)
